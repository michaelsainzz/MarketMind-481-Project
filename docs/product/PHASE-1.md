# Phase 1 — NBA data and first learned win forecast

**Complete December 5, 2026.** Remaining evidence carries over to
[Pre-Phase 2](PRE-PHASE-2.md). **Planning approved December 1, 2026.** The December 8 course release follows
the [Phase 0 scope](../PROJECT.md#december-8-course-release-phase-0). Phase 1
starts with NBA regular-season pregame winners and asks whether a supervised
model can produce better win probabilities than the existing Elo baseline.
This plan records the work and acceptance criteria. The first model is
[merged](../tasks/MM-902.md) and remains experimental after missing the
calibration safeguard. See the [verified delivery status](../STATUS.md#phase-1-build-queue)
for the merged calibration follow-up and experimental dashboard.

## What we have

| Input | Repository evidence and treatment |
| --- | --- |
| NBA game identity, teams, schedule date, UTC tipoff, game status, venue flag when available, and final scores | Parsed by the existing [NBA data adapter](../../marketmind_dashboard/nba.py). Enough for prior-game form, point differential and rest features. Final scores for the target game are evaluation labels. |
| Current-season history | The checked-in [Elo replay fixture](../examples/nba-elo-backtest-2026-12-01.json) has 296 regular-season finals covering all 30 teams, October 20–November 29, 2026. The December 1 release-verification schedule capture contained 311 usable regular-season finals through December 1. Neither establishes multi-season coverage or exact historical result-publication times. |
| Live scores, observed Kalshi prices and evaluation | Existing [Phase 0 handoff](../STATUS.md#phase-0-build-queue). NBA status and tipoff gate eligibility. Market quotes stay a separate comparison. The December 1 backtest had eight games and the prospective sample was empty. |
| Possessions, team box-score rates, player availability and lineups | These inputs lack a verified historical store in the repository. Audit source stability, permitted use, field definitions, coverage and publication timestamps before using them. See the [NBA stats glossary](https://www.nba.com/stats/help/glossary) for definitions. |

## First experiment

Train a regularized logistic-regression classifier to estimate the home
team's win probability. It learns feature weights from prior NBA results.
Use one versioned feature vector per NBA game and produce a complementary
away probability. Use the baseline `nba-elo-v1` home probability at the
common cutoff, transformed to log-odds using a fixed clipping rule. Add the
home-minus-away differences in rolling point differential and win rate
(proposed trailing 5 and 10 games), plus schedule-based rest and venue.
Report missing features and their reasons. Use only team-level inputs with
defensible pregame availability.

Train the fitted Elo-only reference with the identical clipped log-odds,
cutoff, training windows and preprocessing for that input. Compare the
full model to that fit and unchanged `nba-elo-v1`. This tests whether the
added features help beyond adjusting Elo probabilities.
Use the same outcome and historical forecast cutoff in each run. A
gradient-boosted model and richer box-score or player inputs are candidates
for Phase 2, after the first experiment has a reproducible baseline.
Runtime tool-calling research remains Phase 4.

## Data and evaluation contract

1. **Audit sources and freeze a dataset.** Confirm which seasons can be read
   reproducibly. Aim for at least two complete regular seasons, with one
   reserved for a final holdout. Inventory expected and usable games by
   team and season, duplicate and conflicting records, missing fields and
   gaps in publication evidence. Record stable game/team IDs, tipoffs,
   final results and their source and availability evidence. Keep later
   captures with their actual observation time. If the archive is smaller,
   continue with an offline development run and label it exploratory.
2. **Freeze the forecast rules.** Start by testing a common issuance lead
   time such as 60 minutes before scheduled tipoff. Record the rule before
   running the holdout. Result-based features use only completed prior games
   whose availability can be justified at that cutoff. When result
   publication times are absent, use a documented conservative reconstruction
   such as the earlier-NBA-date and 24-hour rule. Derive rest and back-to-back
   indicators from the schedule known at cutoff, with its own availability
   evidence. Mark them unavailable where schedule history is unverified.
   Preserve publication and retrieval times when available. Mark reconstructed
   and prospective rows separately. Version the source manifest, feature
   formulas, cold-start policy and model artifact. Test late results,
   schedule revisions, back-to-backs, conflicting identities and missing history.
3. **Train, tune and test in time order.** Fit scaling, imputation, weights
   and any calibration using only their designated earlier windows. Tune
   on chronological validation blocks and reserve later dates for the final
   comparison. Use NBA game dates to group each slate and align models on
   identical games and cutoffs. Compare with unchanged Elo, fitted Elo-only
   and a 50/50 reference. Report coverage, skips, ties, winner accuracy,
   Brier score, log loss and calibration with sample sizes and paired
   uncertainty. See the [evaluation protocol](../EVALUATION.md) and
   [scikit-learn guidance on leakage](https://scikit-learn.org/stable/common_pitfalls.html).
4. **Decide from held-out results.** Use lower Brier score as the primary
   improvement measure and log loss and calibration as safeguards.
   Predeclare the minimum meaningful gain, uncertainty method, acceptable
   coverage loss and any safeguard thresholds on validation data before
   opening the holdout. Publish inconclusive and negative results. Show
   the first learned forecast as experimental if the evidence is limited.
   An independent reviewer verifies chronology, cohort alignment and the
   reproducible run before any superiority claim. Keep a separate
   prospective record of forecasts actually saved before tipoff.

## Dashboard acceptance for the planned pilot

- Rename the existing baseline section to **Elo Win Forecast**. Keep both
  team probabilities, the model version and cutoff visible where eligible.
- A reviewed pilot can show **Statistical Win Forecast (Experimental)** as
  a separate section for the same matchup. Display its model version, cutoff,
  feature availability and source evidence. Kalshi asks retain their own
  units and observation time. The pilot must work on a labeled offline
  replay and preserve the same live pregame gate as Elo.
- A missing source, unavailable model or insufficient history gets a reason
  in the new panel. Elo and existing market data remain usable when their
  own inputs qualify. If both forecasts are present, both appear in exports
  with distinct model IDs and row-level provenance. Keep Phase 0 logs
  readable and report paired model results separately from market coverage.

## Work order and suggested owners

| Work | First deliverable | Suggested owner / state |
| --- | --- | --- |
| MM-901 — Data and feature audit | [Source and coverage audit](MM-901-SOURCES.md), [versioned feature contract](MM-901-CONTRACT.md) and historical cutoff sample. Technical enabler. | Michael (confirmed owner) / Complete. [Frozen historical handoff](../tasks/MM-902-HANDOFF.md) |
| MM-902 — First learned model | Reproduce a chronological experiment with the three references above and a small feature ablation. Phase 2 expands datasets and candidates after the pilot. | Michael / Complete in PR #19. [Results](../tasks/MM-902.md): Brier gain, calibration gate missed, experimental |
| MM-902-B — Calibration follow-up | Development-only candidate comparisons and descriptive 2025–26 reanalysis. The first independent v2 global calibration screen uses the full 2026–27 season with the original skill gates and shared cohort criteria. | Michael / Complete in PR #20 (`a27865a`). [Global calibration screen](../tasks/MM-902-B.md). |
| MM-908 — Forecast presentation | Record the paired export and dashboard contract, then show an eligible experimental model beside Elo in a separately reviewed pilot. | Shared / Complete in PR #21 (`c39de90`). [Verified integration](../tasks/MM-908.md). |

The team confirms assignments. The PM coordinates separate review. This
planning slice used the merged Phase 0 code and saved public evidence.
No new data source or model dependency was installed for the plan.

## MM-908-A — Model-to-market comparison

[MM-908-A](../tasks/MM-908-A.md) displays each team's eligible Elo and
experimental probabilities beside its own matched Kalshi YES ask. It shows
signed gross gaps, quote freshness, liquidity and missing coverage, with
fee and fill assumptions. Prices stay downstream from the forecasts.
[PR #23](https://github.com/michaelsainzz/MarketMind-481-Project/pull/23)
verified the private-artifact replay and two eligible public pregame matchups.
The December 8 Phase 0 release gate remains unchanged.

## MM-908-B — Paper budget and payout preview

[MM-908-B](../tasks/MM-908-B.md) adds a read-only preview for one
hypothetical position. For each eligible team it shows whole contracts, cost,
win payout, win profit and loss at the team’s observed YES ask, before fees.
A user can compare both teams or choose neither. It reuses the MM-908-A
eligibility gates and withdraws at tipoff. [PR #25](https://github.com/michaelsainzz/MarketMind-481-Project/pull/25)
merged after independent Codex review. Paper positions, settlement and
bankroll tracking remain future work.

## Phase 1 closeout evidence

The integrated regression suite and private-artifact replay passed. The
December 4 public pregame check recorded two eligible games, and a
controlled-clock test verified withdrawal at tipoff and confirmed start.
Both December 4 observations were resolved against NBA finals on
December 5. Both models picked both winners. The experimental model's mean
Brier score was 0.177, against 0.239 for Elo and 0.250 for 50/50, on two
games. See the [MM-908-A outcomes](../tasks/MM-908-A.md#december-4-outcomes).
Two games show only that the pipeline works end to end, not skill.

**Phase 1 is complete.** It answered its question: the learned model beat
both Elo references on held-out Brier score but missed the calibration
safeguard, so it stays experimental, as the plan allows. Three pieces of
evidence carry over to [Pre-Phase 2](PRE-PHASE-2.md): the larger
prospective record ([MM-910](../tasks/MM-910.md), draft protocol), the
v2 calibration confirmation on the full 2026–27 season, and the
schedule-history inputs (rest, back-to-back, venue) that MM-902 had to
leave out. Model promotion still requires additional evidence.
