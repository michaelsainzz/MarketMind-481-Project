# Current handoff — December 1, 2026

**Active release: Phase 0 NBA pregame winner forecasts, Tuesday, December 8.**
See [course scope and product direction](PROJECT.md).
[NBA-006 Elo and forecast export](tasks/NBA-006.md) supplies the baseline for
[NBA-005 release verification](tasks/NBA-005.md).

## Evidence available

[NBA-001](tasks/NBA-001.md) records working public NBA and Kalshi reads and a
real Indiana–Cleveland match. The NBA season schedule includes final scores for
303 completed regular-season games in the captured response. The ordinary NBA
CDN and stats hosts had access issues on the tested machine, so use the verified
schedule origin for the next implementation step and keep a replay fallback.

[PR #4](https://github.com/michaelsainzz/MarketMind-481-Project/pull/4) merged
the shared matcher and offline replay. [PR #9](https://github.com/michaelsainzz/MarketMind-481-Project/pull/9)
merged the live dashboard, scores, observed Kalshi asks and pregame evaluation
path at `f7943b4`. Its merge record reports separate re-review of `7ea6a14`
and 68 passing application tests. These checks cover the merged component. NBA-006 adds the Elo path and
historical backtest. NBA-005 tracks combined release rehearsal and the
prospective forecast sample.
The optional local paper ledger is on main and has limited fill assumptions.

## Active Phase 0 build queue

| Task | Outcome | Dependencies | State |
| --- | --- | --- | --- |
| [NBA-001](tasks/NBA-001.md) | Verify public feeds, one matchup and results availability | — | Smoke check recorded |
| [NBA-002](tasks/NBA-002.md) | Shared records, public reads and deterministic pregame matching | NBA-001 | Merged in PR #4 after separate review |
| [NBA-003](tasks/NBA-003.md) | Live slate, observation log, outcome evaluation and optional local ledger | NBA-002 | Merged in PR #9 after separate re-review |
| [NBA-004](tasks/NBA-004.md) | Streamlit matchup view and replay | NBA-002; live extension via NBA-003 | Replay merged in PR #4 and live view in PR #9. Forecast wiring supplied by NBA-006 |
| [NBA-006](tasks/NBA-006.md) | Implement and connect chronological Elo, replay forecast and CSV output | NBA-002/003/004 | Elo implemented. See task and PR for verification evidence |
| [NBA-005](tasks/NBA-005.md) | Verify combined app, report available prospective results and rehearse release | NBA-002/003/004/006 | Pending combined release rehearsal and prospective evidence |

For the shared data shape, carry the NBA game ID, schedule date, UTC tipoff,
status and canonical teams. Attach a market observation with its ticker,
YES team, ask and observation time. Keep the forecast and its cutoff separate.
Use [ORCHESTRATION.md](ORCHESTRATION.md) for parallel assignments and review.

## Previous work

The November setup added the agent instructions, one accountable PM,
specialist work in separate worktrees, a separate review pass, and repository
CI. The [product backlog](product/BACKLOG.md) records proposed post-MVP work
and preserves the historical November stories. The December release defers
richer data and modeling, runtime research, slate-wide decisions, the paper
portfolio and the prospective 30-day experiment.
