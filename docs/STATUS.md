# Project status

Start with the [submission README](../README.md) to launch the completed
dashboard and walk through the bundled replay. The submission repository
includes the Phase 0 baseline, the Phase 1 experimental model, and the Phase 1.5
insight and recap controls. See the [submission review](tasks/DOC-002.md).

## December release and development history

**December 8 course release: Phase 0 engineering and release rehearsal complete.**
See [course scope](PROJECT.md) and the [NBA-005 verification and December 1
backtest](tasks/NBA-005.md). The release candidate was checked in a fresh
Python 3.11 environment. The December 1 accessible logs contain no eligible pregame
Elo forecast. Two December 4 pregame observations now provide initial
prospective evidence, resolved against NBA finals on December 5. The
[December 4 CSV](examples/marketmind-pregame-2026-12-04.csv) contains the two
team-collected observations used in the course report.

**Phase 1 complete.** The learned model beat Elo on Brier score over a
full held-out season but missed the calibration safeguard, so it stays
experimental. The unfinished Phase 1 evidence carries over to
[Pre-Phase 2](product/PRE-PHASE-2.md), deferred until after the
December 10 presentation.

<a name="phase-1-build-queue"></a>

## Phase 1 build queue (Complete)

The [Phase 1 plan](product/PHASE-1.md) defines the scope and acceptance
criteria. The December 8 course release remains Phase 0.

| Task | Outcome | Dependencies | Verified state |
| --- | --- | --- | --- |
| [MM-901](tasks/MM-901.md) | Versioned NBA pregame data | NBA-002, NBA-006 | Complete in [PR #15](https://github.com/michaelsainzz/MarketMind-481-Project/pull/15) (`917fae8`). Four verified seasons, 4,920 games and a reproducible private bundle. |
| [MM-902](tasks/MM-902.md) / [MM-902-A](tasks/MM-902-A.md) | Frozen forecast and paired historical evaluation | MM-901, NBA-006 | Complete in [PR #19](https://github.com/michaelsainzz/MarketMind-481-Project/pull/19) (`48d0e4b`), with the evaluator from [PR #17](https://github.com/michaelsainzz/MarketMind-481-Project/pull/17) (`23ac7c6`). Brier improved against both Elo references. The calibration safeguard was missed. The model stays experimental. |
| [MM-902-B](tasks/MM-902-B.md) | Calibration diagnostics and protocol | MM-902, MM-901 private bundle | Complete in [PR #20](https://github.com/michaelsainzz/MarketMind-481-Project/pull/20) (`a27865a`). Diagnostic rework preserves the frozen model and original holdout. The proposed v2 screen covers global calibration. |
| [MM-908](tasks/MM-908.md) | Experimental forecast alongside Elo and Kalshi, with paired export | NBA-004, NBA-006, MM-902 | Complete in [PR #21](https://github.com/michaelsainzz/MarketMind-481-Project/pull/21) (`c39de90`). Real-artifact replay and time-controlled live serving verified. December 4 public pregame verification is recorded in the MM-908-A task. |
| [MM-908-A](tasks/MM-908-A.md) | Per-team model-to-ask comparisons and estimated gross edge | MM-908, validated pregame quotes | Complete in [PR #23](https://github.com/michaelsainzz/MarketMind-481-Project/pull/23). Verified on the reviewed freeze in replay and two public pregame matchups. |
| [MM-908-B](tasks/MM-908-B.md) | Two-team paper budget and win/loss payout preview | MM-908-A, validated pregame YES asks | Complete in [PR #25](https://github.com/michaelsainzz/MarketMind-481-Project/pull/25) (`f1585c6`). Codex accepted after four review rounds. Exact whole-contract preview, adopted into the MM-909 design. Preview only; no position is saved. |
| [MM-909](tasks/MM-909.md) | Dashboard visual redesign: theme, wide layout, two-team probability header | NBA-004, MM-908, MM-908-A | Complete in [PR #26](https://github.com/michaelsainzz/MarketMind-481-Project/pull/26) (`da52ae7`). Antigravity accepted with no blocking findings; low findings addressed in a follow-up. Presentation only. |

The Phase 1 experimental dashboard shows per-team gross comparisons with
matched Kalshi YES asks. The reviewed MM-902 model, now bundled with the repository, reproduced the
demo replay. A December 4 check captured matched quotes and both forecasts
before tipoff for Philadelphia–Atlanta and San Antonio–Dallas. A paper budget
preview shows each eligible team's cost, win payout and loss before fees.
Both December 4 games were resolved on December 5: both models picked both
winners. On these two games the experimental model's Brier score was 0.177,
against 0.239 for Elo ([outcomes](tasks/MM-908-A.md#december-4-outcomes)).
The larger prospective sample moved to Pre-Phase 2. The December 8
course scope remains Phase 0.

A fresh clone now runs the full demo, including the experimental panel and
Live today, after `pip install -r requirements-dashboard.txt`. See the
December 4 decision on shipping the reviewed coefficients.

## Phase 1.5 build queue (Complete — December 7)

[Automated Game Recap & Insight Generator](product/PHASE-1-5.md) is a bounded optional explanation layer; Michael Sainz owns every task. Phase 0 release and deferred Pre-Phase 2 remain unchanged.

| Task | Assignment | Rough effort | Dependencies | State |
| --- | --- | --- | --- | --- |
| [MM-AI-001 — Local LLM integration](tasks/MM-AI-001.md) | Install Ollama on the development machine, configure Qwen 3.5 9B and implement a Python client with bounded requests and error handling. | 30–45 min | Python 3.11+ | Complete in [PR #32](https://github.com/michaelsainzz/MarketMind-481-Project/pull/32), Codex-accepted |
| [MM-AI-002 — Game context builder](tasks/MM-AI-002.md) | Aggregate Elo, experimental logistic forecasts, eligible market prices and available feature contributions into versioned JSON. | 45–60 min | NBA-003, NBA-006 and MM-908 | Complete in [PR #33](https://github.com/michaelsainzz/MarketMind-481-Project/pull/33), Codex-accepted |
| [MM-AI-003 — Insight generation](tasks/MM-AI-003.md) | Create pregame and postgame prompts, structured responses and factual grounding rules. | 45–60 min | MM-AI-001 and MM-AI-002 | Complete in [PR #35](https://github.com/michaelsainzz/MarketMind-481-Project/pull/35), Codex-accepted |
| [MM-AI-004 — Dashboard integration](tasks/MM-AI-004.md) | Display, generate and cache pregame insights and final recaps in the existing game dashboard. | 30–45 min | MM-AI-002 and MM-AI-003 | Complete in [PR #36](https://github.com/michaelsainzz/MarketMind-481-Project/pull/36), Codex-accepted |
| [MM-AI-005 — Quality assurance](tasks/MM-AI-005.md) | Test upcoming and completed games, numerical accuracy, hallucinations and missing-data handling end to end. | 30–60 min | MM-AI-001 through MM-AI-004 | Complete in [PR #37](https://github.com/michaelsainzz/MarketMind-481-Project/pull/37), agy-accepted |

## Pre-Phase 2 queue (Deferred)

[Pre-Phase 2](product/PRE-PHASE-2.md) holds the Phase 1 evidence that
carries over. None of it changes the Phase 1 result or the December 10
presentation. Work starts after the presentation.

| Task | Outcome | Dependencies | Verified state |
| --- | --- | --- | --- |
| [MM-910](tasks/MM-910.md) | Frozen prospective collection protocol (`prospective-v1`) and 30-day report | MM-908, NBA-003, MM-902-A evaluator | Draft, deferred until after the December 10 presentation. Not built; needs three scoring additions, scheduler approval and a freeze commit before collection starts. |
| MM-902-B v2 confirmation | One independent run of the v2 calibration screen on the full 2026–27 regular season | MM-902-B, frozen MM-902 model, season end | Waiting on the season to end in April 2027. |
| MM-911 (proposed) | Schedule-history audit for rest, back-to-back and venue inputs | MM-901 contract | Proposed; no task record yet. |

<a name="phase-0-build-queue"></a>

## Phase 0 build queue (Complete)

| Task | Outcome | Dependencies | Verified state |
| --- | --- | --- | --- |
| [NBA-001](tasks/NBA-001.md) | Verify public feeds, one matchup and results availability | — | Complete. Original public NBA/Kalshi smoke and December 1 final-score recheck recorded |
| [NBA-002](tasks/NBA-002.md) | Shared records, public reads and deterministic pregame matching | NBA-001 | Complete in [PR #4](https://github.com/michaelsainzz/MarketMind-481-Project/pull/4). Separate review and failure cases passed |
| [NBA-003](tasks/NBA-003.md) | Live slate, observation log, outcome evaluation and optional local ledger | NBA-002 | Complete in [PR #9](https://github.com/michaelsainzz/MarketMind-481-Project/pull/9). Separate review and combined application checks passed |
| [NBA-004](tasks/NBA-004.md) | Streamlit matchup view and replay | NBA-002; live extension via NBA-003 | Complete. Replay in PR #4, Live today in PR #9, Elo in PR #11, combined rehearsal in NBA-005 |
| [NBA-005](tasks/NBA-005.md) | Verify combined release, rehearse dashboard and report observed sample | NBA-002/003/004/006 | Release verification complete. Public post-tipoff and fixture pregame paths checked for the rehearsal. The December 4 paired sample is recorded above. |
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
