# Current handoff — December 4, 2026

**December 8 course release: Phase 0 engineering and release rehearsal complete.**
See [course scope](PROJECT.md) and the [NBA-005 verification and December 1
backtest](tasks/NBA-005.md). The release candidate was checked in a fresh
Python 3.11 environment. The December 1 accessible logs contain no eligible pregame
Elo forecast. A live pregame window and prospective forecast sample remain
evidence gaps for measuring predictive performance.

## Phase 1 build queue

The [Phase 1 plan](product/PHASE-1.md) defines the scope and acceptance
criteria. The December 8 course release remains Phase 0.

### December 4 independent verification

This checkpoint supersedes the earlier delivery notes in the queue below
while the two review branches are open.

| Task | Verified state |
| --- | --- |
| MM-901 / MM-902 / MM-902-A | Historical data, evaluation and the frozen model are merged. MM-901 landed in #15, evaluation in #17 and the integrated model in #19 (`48d0e4b`). The published holdout still misses the calibration safeguard. |
| MM-902-B | [PR #20](https://github.com/michaelsainzz/MarketMind-481-Project/pull/20) needs rework at `6ec82fb`. Development and post-hoc outputs reproduced. Keep the freeze experimental. Document v2 as a global calibration screen and preserve the original result and shared-cohort rules. |
| MM-908 | [PR #21](https://github.com/michaelsainzz/MarketMind-481-Project/pull/21) needs rework at `dab0861`. The reviewed artifact rendered the Dec 1 replay correctly. Replay history failure and paired cutoff/freeze validation need fixes. The Dec 4 morning public check found three completed games and zero eligible prospective rows. |
| [MM-908-A](tasks/MM-908-A.md) | Planned P1 child. Add per-team, gross-only model-to-ask comparisons after MM-908 is merged and Michael assigns Claude. |

PRs #20 and #21 overlap in STATUS, DECISIONS and the Phase 1 plan. After the
first PR merges, reconcile the other branch with main and run the combined
suite. After both land, fold these checkpoint states into the primary queue.
Phase 1 remains open. The December 8 course scope remains Phase 0. A statistical
replay is available on the review branch as an experimental demonstration; live
pregame forecasts and settled prospective scores remain unverified.

### Earlier delivery notes

| Task | Outcome | Dependencies | State |
| --- | --- | --- | --- |
| [MM-901](tasks/MM-901.md) | Audit NBA sources and deliver the versioned pregame data interface | NBA-002 data contract; NBA-006 baseline | Complete. Michael accountable. Four verified seasons, 4,920 games and a reproducible private bundle |
| MM-902 | Train and evaluate the first statistical win forecast on the same games and cutoffs as Elo | MM-901 data and feature contract; NBA-006 baseline | [Holdout evaluated](tasks/MM-902.md). Brier improved against both Elo references. Calibration gate missed. Independent review passed. GitHub delivery pending |
| MM-908 | Keep **Elo Win Forecast** visible. Add a separate experimental forecast and paired export with model provenance | NBA-004 dashboard; NBA-006 baseline; MM-902 reviewed model for integration | Design can begin. Integration depends on model review |

<a name="phase-0-build-queue"></a>

## Phase 0 build queue (Complete)

| Task | Outcome | Dependencies | Verified state |
| --- | --- | --- | --- |
| [NBA-001](tasks/NBA-001.md) | Verify public feeds, one matchup and results availability | — | Complete. Original public NBA/Kalshi smoke and December 1 final-score recheck recorded |
| [NBA-002](tasks/NBA-002.md) | Shared records, public reads and deterministic pregame matching | NBA-001 | Complete in [PR #4](https://github.com/michaelsainzz/MarketMind-481-Project/pull/4). Separate review and failure cases passed |
| [NBA-003](tasks/NBA-003.md) | Live slate, observation log, outcome evaluation and optional local ledger | NBA-002 | Complete in [PR #9](https://github.com/michaelsainzz/MarketMind-481-Project/pull/9). Separate review and combined application checks passed |
| [NBA-004](tasks/NBA-004.md) | Streamlit matchup view and replay | NBA-002; live extension via NBA-003 | Complete. Replay in PR #4, Live today in PR #9, Elo in PR #11, combined rehearsal in NBA-005 |
| [NBA-005](tasks/NBA-005.md) | Verify combined release, rehearse dashboard and report observed sample | NBA-002/003/004/006 | Release verification complete. Public post-tipoff and fixture pregame paths checked. Prospective sample empty |
| [NBA-006](tasks/NBA-006.md) | Implement and connect chronological Elo, replay and CSV | NBA-002/003/004 | Complete in [PR #11](https://github.com/michaelsainzz/MarketMind-481-Project/pull/11). Separate review, 81 tests and an independent Elo recomputation passed |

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
