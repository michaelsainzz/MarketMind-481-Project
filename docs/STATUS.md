# Current handoff — December 1, 2026

**Active release: NBA pregame winner forecasts, Tuesday, December 8.**
Start with [PROJECT.md](PROJECT.md). GitHub contains the agent workflow and data
verification record. [PR #4](https://github.com/michaelsainzz/MarketMind-481-Project/pull/4) includes NBA-002 and the NBA-004 offline dashboard.

## Evidence available

[NBA-001](tasks/NBA-001.md) records working public NBA and Kalshi reads and a
real Indiana–Cleveland match. The NBA season schedule includes final scores for
303 completed regular-season games in the captured response. The ordinary NBA
CDN and stats hosts had access issues on the tested machine, so use the verified
schedule origin for the next implementation step and keep a replay fallback.

## Active build queue

| Task | Outcome | Dependency | State |
| --- | --- | --- | --- |
| NBA-001 | Verify public feeds, one matchup and results availability | — | Smoke check passed |
| NBA-002 | Shared data shape, source reads, Kalshi event parsing, and deterministic pregame matching/gating | NBA-001 | Separate review passed in PR #4 |
| NBA-003 | Live NBA/Kalshi slate, observation log, outcome evaluation and simulated paper trading (Dustin) | NBA-002 | Implemented on `feat/nba-003-market-eval`; Live scores and fixes for #5–#8 verified; release integration review pending |
| NBA-006 | Build the chronological Elo model and forecast export (formerly NBA-003) | Shared data shape | Not started in repo; suggested owner Michael |
| NBA-004 | Build the Streamlit matchup view and replay mode | Shared data shape; integration needs NBA-002/003 | Offline replay uses the shared matcher in PR #4; Elo and live integration pending |
| NBA-005 | Review the combined app, collect early outcomes, and rehearse the release | NBA-002–004 | Pending |

For the shared data shape, carry the NBA game ID, schedule date, UTC tipoff,
status and canonical teams. Attach a market observation with its ticker,
YES team, ask and observation time. Keep the forecast and its cutoff separate.
Use [ORCHESTRATION.md](ORCHESTRATION.md) for parallel assignments and review.

## Previous work

The November setup added the agent instructions, one accountable PM,
specialist work in separate worktrees, a separate review pass, and repository
CI. The [old backlog](product/BACKLOG.md) is retained for history. Application
integrations, evaluation runs, and cross-provider orchestration have yet to be
demonstrated.
