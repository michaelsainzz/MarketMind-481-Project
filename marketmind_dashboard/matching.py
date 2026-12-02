"""Deterministic NBA-to-Kalshi matchup and pregame gating rules.

Matching requires both canonical team codes, the NBA schedule date, a valid
``yes_sub_title`` and ``WinnerRule`` per contract, and a pregame observation
strictly before the NBA UTC tipoff. Kalshi ``close_time`` is never used as the
pregame gate.
"""

from __future__ import annotations

from datetime import date
import re
from typing import Sequence

from .kalshi import MONTH_CODES
from .models import (
    Forecast,
    Game,
    MarketEvent,
    MatchState,
    Matchup,
    Quote,
    Team,
)


_EVENT_TICKER_RE = re.compile(
    r"^KXNBAGAME-(\d{2})([A-Z]{3})(\d{2})([A-Z]{3})([A-Z]{3})$"
)
_MONTH_TO_NUM = {code: idx for idx, code in enumerate(MONTH_CODES, start=1)}
_KALSHI_TEAM_ALIASES = {"LAC": "los angeles c", "LAL": "los angeles l"}


def parse_event_ticker(event_ticker: str) -> tuple[date, str, str] | None:
    """Parse ``KXNBAGAME-YYMMMDDAAA HHH`` into ``(schedule_date, away, home)``."""
    match = _EVENT_TICKER_RE.match(event_ticker.strip())
    if not match:
        return None
    yy, mmm, dd, away_code, home_code = match.groups()
    month = _MONTH_TO_NUM.get(mmm)
    if month is None:
        return None
    try:
        scheduled = date(2000 + int(yy), month, int(dd))
    except ValueError:
        return None
    return scheduled, away_code, home_code


def _team_matches_name(team: Team, candidate: str) -> bool:
    normalized = " ".join(candidate.strip().lower().split())
    if not normalized:
        return False
    accepted = {
        team.city.strip().lower(),
        team.name.strip().lower(),
        team.label.strip().lower(),
    }
    return normalized in accepted or normalized == _KALSHI_TEAM_ALIASES.get(team.code)


def _valid_forecast(game: Game, forecast: Forecast | None) -> Forecast | None:
    if forecast is None:
        return None
    if not forecast.is_pregame(game):
        return None
    return forecast


def _reject(
    game: Game,
    state: MatchState,
    detail: str,
    *,
    event: MarketEvent | None = None,
    forecast: Forecast | None = None,
) -> Matchup:
    return Matchup(
        game=game,
        state=state,
        detail=detail,
        event=event,
        quotes={},
        forecast=forecast,
    )


def _select_event(
    game: Game, events: Sequence[MarketEvent]
) -> tuple[MarketEvent | None, MatchState | None, str | None]:
    if not events:
        return None, MatchState.NO_MARKET, "No Kalshi market event provided"
    if len(events) == 1:
        return events[0], None, None

    game_teams = (game.away.code, game.home.code)
    exact_matches: list[MarketEvent] = []
    team_matches_wrong_date: list[MarketEvent] = []
    date_matches_wrong_team: list[MarketEvent] = []

    for event in events:
        parsed = parse_event_ticker(event.event_ticker)
        if parsed is None or event.series_ticker != "KXNBAGAME":
            continue
        event_date, away_code, home_code = parsed
        event_teams = (away_code, home_code)
        if event_date == game.schedule_date and event_teams == game_teams:
            exact_matches.append(event)
        elif event_teams == game_teams:
            team_matches_wrong_date.append(event)
        elif event_date == game.schedule_date:
            date_matches_wrong_team.append(event)

    if len(exact_matches) > 1:
        return (
            None,
            MatchState.AMBIGUOUS_MARKET,
            f"Multiple Kalshi events match {game.label} on {game.schedule_date.isoformat()}",
        )
    if len(exact_matches) == 1:
        return exact_matches[0], None, None
    if team_matches_wrong_date:
        return (
            None,
            MatchState.DATE_MISMATCH,
            f"Kalshi event date does not match NBA schedule date {game.schedule_date.isoformat()}",
        )
    if date_matches_wrong_team:
        return (
            None,
            MatchState.TEAM_MISMATCH,
            f"No Kalshi event matches both {game.away.code} and {game.home.code}",
        )
    return None, MatchState.NO_MARKET, f"No Kalshi event matches {game.label}"


def _validate_quote_contract(
    game: Game, event: MarketEvent, quote: Quote, *, pregame: bool = True
) -> tuple[Team | None, MatchState | None, str | None]:
    if pregame and quote.observed_at >= game.tipoff:
        return (
            None,
            MatchState.NOT_PREGAME,
            f"Kalshi quote {quote.ticker} observed at or after NBA tipoff",
        )

    expected_prefix = f"{event.event_ticker}-"
    if not quote.ticker.startswith(expected_prefix):
        return (
            None,
            MatchState.INVALID_TICKER,
            f"Contract ticker {quote.ticker} does not belong to {event.event_ticker}",
        )

    suffix = quote.ticker[len(expected_prefix) :]
    if suffix != quote.team_code or len(suffix) != 3 or not suffix.isalpha():
        return (
            None,
            MatchState.INVALID_TICKER,
            f"Contract ticker {quote.ticker} has invalid team suffix",
        )

    if quote.team_code == game.away.code:
        team, opponent = game.away, game.home
    elif quote.team_code == game.home.code:
        team, opponent = game.home, game.away
    else:
        return (
            None,
            MatchState.TEAM_MISMATCH,
            f"Contract team {quote.team_code} is not in {game.away.code}/{game.home.code}",
        )

    if not _team_matches_name(team, quote.yes_team_name) or _team_matches_name(
        opponent, quote.yes_team_name
    ):
        return (
            None,
            MatchState.INVALID_CONTRACT,
            f"Contract {quote.ticker} yes_sub_title {quote.yes_team_name!r} does not match {team.label}",
        )

    rule = quote.rule
    if rule is None:
        return (
            None,
            MatchState.INVALID_CONTRACT,
            f"Contract {quote.ticker} is missing a valid team-winner rule",
        )
    if rule.scheduled_date != game.schedule_date:
        return (
            None,
            MatchState.DATE_MISMATCH,
            f"Contract {quote.ticker} rule date {rule.scheduled_date.isoformat()} does not match {game.schedule_date.isoformat()}",
        )

    matches_away_home = (
        _team_matches_name(game.away, rule.team_a)
        and _team_matches_name(game.home, rule.team_b)
    ) or (
        _team_matches_name(game.home, rule.team_a)
        and _team_matches_name(game.away, rule.team_b)
    )
    if not matches_away_home:
        return (
            None,
            MatchState.TEAM_MISMATCH,
            f"Contract {quote.ticker} rule teams ({rule.team_a} vs {rule.team_b}) do not match {game.label}",
        )

    if not _team_matches_name(team, rule.yes_team_name) or _team_matches_name(
        opponent, rule.yes_team_name
    ):
        return (
            None,
            MatchState.INVALID_CONTRACT,
            f"Contract {quote.ticker} rule YES team {rule.yes_team_name!r} does not match {team.label}",
        )

    return team, None, None


def current_quotes(game: Game, event: MarketEvent | None) -> dict[str, Quote]:
    """Return the event's validated contracts by team code, ignoring the tipoff gate.

    Applies the same series, event-ticker, YES-team and winner-rule checks as
    :func:`match_game` but not the pregame check, so a game underway can still
    show its current Kalshi asks. These quotes are display-only: they are not a
    pregame comparison and never feed the observation log or evaluation.
    """
    if event is None or event.series_ticker != "KXNBAGAME":
        return {}
    parsed = parse_event_ticker(event.event_ticker)
    if parsed != (game.schedule_date, game.away.code, game.home.code):
        return {}
    quotes: dict[str, Quote] = {}
    for quote in event.quotes.values():
        team, err_state, _ = _validate_quote_contract(game, event, quote, pregame=False)
        if err_state is None and team is not None:
            if team.code in quotes:
                return {}  # two contracts for one team: ambiguous, show nothing
            quotes[team.code] = quote
    return quotes


def match_game(
    game: Game,
    events: MarketEvent | Sequence[MarketEvent] | None,
    *,
    forecast: Forecast | None = None,
) -> Matchup:
    """Join an NBA game with its pregame Kalshi event and optional forecast."""
    valid_forecast = _valid_forecast(game, forecast)

    if not game.is_scheduled:
        return _reject(
            game,
            MatchState.NOT_PREGAME,
            f"NBA game {game.game_id} is not pregame (status {game.status}: {game.status_text})",
            forecast=valid_forecast,
        )

    if game.source is not None and not game.is_pregame(game.source.observed_at):
        return _reject(
            game,
            MatchState.NOT_PREGAME,
            "NBA game observation occurred at or after NBA tipoff",
            forecast=valid_forecast,
        )

    if events is None:
        event_list: list[MarketEvent] = []
    elif isinstance(events, MarketEvent):
        event_list = [events]
    else:
        event_list = list(events)

    event, select_state, select_detail = _select_event(game, event_list)
    if event is None:
        assert select_state is not None and select_detail is not None
        return _reject(game, select_state, select_detail, forecast=valid_forecast)

    if event.series_ticker != "KXNBAGAME":
        return _reject(
            game,
            MatchState.INVALID_TICKER,
            f"Unexpected Kalshi series {event.series_ticker!r}",
            event=event,
            forecast=valid_forecast,
        )

    parsed_ticker = parse_event_ticker(event.event_ticker)
    if parsed_ticker is None:
        return _reject(
            game,
            MatchState.INVALID_TICKER,
            f"Malformed Kalshi event ticker {event.event_ticker!r}",
            event=event,
            forecast=valid_forecast,
        )

    event_date, ticker_away, ticker_home = parsed_ticker
    if event_date != game.schedule_date:
        return _reject(
            game,
            MatchState.DATE_MISMATCH,
            f"Kalshi event date {event_date.isoformat()} does not match NBA schedule date {game.schedule_date.isoformat()}",
            event=event,
            forecast=valid_forecast,
        )

    if (ticker_away, ticker_home) != (game.away.code, game.home.code):
        return _reject(
            game,
            MatchState.TEAM_MISMATCH,
            f"Kalshi event teams {ticker_away}/{ticker_home} do not match {game.away.code} at {game.home.code}",
            event=event,
            forecast=valid_forecast,
        )

    if not game.is_pregame(event.source.observed_at):
        return _reject(
            game,
            MatchState.NOT_PREGAME,
            "Kalshi event observation occurred at or after NBA tipoff",
            event=event,
            forecast=valid_forecast,
        )

    if not event.quotes:
        return _reject(
            game,
            MatchState.NO_MARKET,
            f"Kalshi event {event.event_ticker} contains no contracts",
            event=event,
            forecast=valid_forecast,
        )

    validated_teams: set[str] = set()
    matched_quotes: dict[str, Quote] = {}
    first_rejection: tuple[MatchState, str] | None = None
    for quote in event.quotes.values():
        team, err_state, err_detail = _validate_quote_contract(game, event, quote)
        if err_state is not None:
            assert err_detail is not None
            if err_state is MatchState.NOT_PREGAME:
                return _reject(
                    game, err_state, err_detail, event=event, forecast=valid_forecast
                )
            if first_rejection is None:
                first_rejection = err_state, err_detail
            continue
        assert team is not None
        if team.code in validated_teams:
            return _reject(
                game,
                MatchState.AMBIGUOUS_MARKET,
                f"Multiple contracts found for {team.code} in {event.event_ticker}",
                event=event,
                forecast=valid_forecast,
            )
        validated_teams.add(team.code)

        if quote.status.lower() != "active":
            continue
        if quote.ask_cents is None:
            continue
        matched_quotes[team.code] = quote

    if not matched_quotes:
        if first_rejection is not None:
            state, detail = first_rejection
            return _reject(game, state, detail, event=event, forecast=valid_forecast)
        return _reject(
            game,
            MatchState.NO_MARKET,
            f"No active Kalshi contract with an executable YES ask in {event.event_ticker}",
            event=event,
            forecast=valid_forecast,
        )

    detail = f"Matched {len(matched_quotes)} pregame contract(s) in {event.event_ticker}"
    if first_rejection is not None:
        detail = f"{detail}. Excluded contract: {first_rejection[1]}"
    return Matchup(
        game=game,
        state=MatchState.MATCHED,
        detail=detail,
        event=event,
        quotes=matched_quotes,
        forecast=valid_forecast,
    )
