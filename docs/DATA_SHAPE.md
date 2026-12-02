# MarketMind Shared Data Shape and Matching Rules

This document defines the NBA-002 data contract in `marketmind_dashboard/models.py`
and the matching/gating rules in `marketmind_dashboard/matching.py` for the
forecast (NBA-006), integration/evaluation (NBA-003) and dashboard (NBA-004) owners.

## Layer boundaries

| Module | Responsibility |
| --- | --- |
| `marketmind_dashboard/models.py` | Pure, frozen records (`Source`, `Team`, `Game`, `WinnerRule`, `Quote`, `MarketEvent`, `Forecast`, `MatchState`, `Matchup`) and `DataError`. |
| `marketmind_dashboard/fetching.py` | Read-only public JSON GET helper (`fetch_json`) and `Fetcher` protocol. |
| `marketmind_dashboard/nba.py` | NBA scoreboard and season-schedule parsers/fetchers (`Scoreboard`, `Schedule`). |
| `marketmind_dashboard/kalshi.py` | Kalshi public `KXNBAGAME` event parser/fetcher (`parse_event`, `fetch_event`, `parse_winner_rule`). |
| `marketmind_dashboard/matching.py` | Deterministic NBA-to-Kalshi matching and pregame cutoff gating (`match_game`). |
| `marketmind_dashboard/replay.py` | Reads the saved observation through the same parsers and matcher as live data. |

Raw API dictionaries must not cross adapter boundaries.

## Shared records

### `Source`
- `url: str` — HTTPS source URL.
- `observed_at: datetime` — timezone-aware UTC observation timestamp.

### `Team`
- `code: str` — canonical three-letter NBA tricode (e.g., `IND`, `CLE`).
- `city: str` — team city (e.g., `Indiana`, `Cleveland`).
- `name: str` — team nickname (e.g., `Pacers`, `Cavaliers`).
- `team_id: int | None` — optional NBA numeric team ID.

### `Game`
- `game_id: str` — NBA game ID (e.g., `"0022600319"`).
- `schedule_date: date` — NBA schedule date (`YYYY-MM-DD`).
- `tipoff: datetime` — timezone-aware UTC tipoff (`gameTimeUTC` / `gameDateTimeUTC`).
- `status: int` — `1` (scheduled), `2` (in progress), or `3` (final).
- `status_text: str` — human-readable NBA status text.
- `home: Team`, `away: Team` — distinct canonical teams.
- `home_score: int | None`, `away_score: int | None` — populated only when `status == 3` (final); live/partial scores are omitted.
- `source: Source | None` — NBA feed URL and observation time.

### `WinnerRule`
- `yes_team_name: str`, `team_a: str`, `team_b: str`, `scheduled_date: date`, `raw: str`
- Parsed from Kalshi `rules_primary`; the raw sentence is retained for review.

### `Quote`
- `ticker: str` — Kalshi market ticker (e.g., `KXNBAGAME-26DEC01INDCLE-IND`).
- `team_code: str` — candidate tricode from the market ticker.
- `yes_team_name: str` — Kalshi `yes_sub_title`.
- `ask_cents: Decimal | None` — YES ask in `(0, 100]` cents; `None` if absent, malformed, non-active, or the source supplies a nonpositive or malformed ask size. Older replay records can omit size.
- `observed_at: datetime` — timezone-aware observation timestamp.
- `status: str` — Kalshi contract status (e.g., `"active"`).
- `close_time: datetime | None` — optional Kalshi close time (not used as pregame gate).
- `rule: WinnerRule | None` — parsed `rules_primary`.

### `MarketEvent`
- `event_ticker: str`, `series_ticker: str`, `title: str`, `sub_title: str`, `source: Source`
- `quotes: Mapping[str, Quote]` — keyed by market ticker.

### `Forecast` (NBA-006 Elo; NBA-003 logs and evaluates it)
- `game_id: str`, `cutoff: datetime` (timezone-aware), `home_win_probability: Decimal`, `away_win_probability: Decimal`, `model_version: str`, `source: Source | None`
- Probabilities are in `[0, 1]` and must sum to `1`.
- Kept separate from market quotes; excluded if `game_id` mismatches or `cutoff >= game.tipoff`.

The Elo source is the NBA season schedule snapshot used for ratings. Live
forecast cutoffs are at or after its observation time. Saved historical
reconstructions can cite a later capture and are logged in replay mode.
Both the observation and evaluated-game CSVs export the history source URL
and observation time alongside the forecast.

### `Matchup` (for NBA-004)
- `game: Game`, `state: MatchState`, `detail: str`, `event: MarketEvent | None`, `quotes: Mapping[str, Quote]`, `forecast: Forecast | None`
- `quotes` is keyed by canonical team code (`game.away.code`, `game.home.code`) and includes only validated, active contracts with an executable `ask_cents`.

## Matching and pregame gating rules

`match_game(game, events, *, forecast=None)` enforces checks in this order:
1. **Forecast cutoff**: attaches `forecast` only when `forecast.game_id == game.game_id` and `forecast.cutoff < game.tipoff`.
2. **NBA pregame status**: `game.status` must be `1` (scheduled); in-progress (`2`) and final (`3`) games return `MatchState.NOT_PREGAME`. If an NBA source is present, its observation must also be strictly before tipoff.
3. **Candidate selection**: `None` or empty sequence returns `NO_MARKET`; multiple `KXNBAGAME` candidates with the same schedule date and ordered away/home pair return `AMBIGUOUS_MARKET`.
4. **Event ticker & series**: `series_ticker` must be `"KXNBAGAME"`, event ticker must parse to `(date, away, home)`, event date must equal `game.schedule_date` (`DATE_MISMATCH`), and `(away, home)` must equal `(game.away.code, game.home.code)` (`TEAM_MISMATCH`).
5. **Observation cutoff**: `event.source.observed_at < game.tipoff` and each quote's `observed_at < game.tipoff`; observations at or after tipoff return `NOT_PREGAME` even if NBA `gameStatus` is still `1`. Kalshi `close_time` is never used as the pregame gate.
6. **Per-contract validation**:
   - Contract ticker must be `{event_ticker}-{team_code}` (`INVALID_TICKER`).
   - `team_code` must be `away` or `home` (`TEAM_MISMATCH`), with no duplicates (`AMBIGUOUS_MARKET`).
   - `yes_sub_title` must match the ticker's team and not the opponent (`INVALID_CONTRACT`).
   - `WinnerRule` must be present, match `game.schedule_date` (`DATE_MISMATCH`), match both teams (`TEAM_MISMATCH`), and match the contract's YES team (`INVALID_CONTRACT`). Kalshi's `Los Angeles C` and `Los Angeles L` aliases are specific to `LAC` and `LAL`.
   - A contract that fails identity or rule validation is excluded. If its opponent has a validated ask, that ask remains available and the match detail names the exclusion. If no validated ask remains, the first contract validation failure is returned when present.
   - Only `status == "active"` contracts with `ask_cents is not None` are included in `Matchup.quotes`. If no active contract has an ask, `MatchState.NO_MARKET` is returned.
