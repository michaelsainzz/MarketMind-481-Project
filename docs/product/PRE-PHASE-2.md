# Pre-Phase 2 — Phase 1 carry-over

**Opened December 5, 2026. Not started; deferred until after the
December 10 presentation.**

[Phase 1](PHASE-1.md) is complete. It answered its question: on a full
held-out season, the learned model beat unchanged Elo on Brier score
(−0.0058) and the refit Elo-only model (−0.0025), and both intervals stayed
below zero. It missed the predeclared calibration safeguard, so it stays
experimental. The plan allowed that outcome.

Pre-Phase 2 holds the Phase 1 evidence that couldn't be finished in time.
It doesn't change the Phase 1 result or anything built. It confirms that
result on live games and on independent data, and it fills inputs the
Phase 1 model had to leave out. [Phase 2](../PROJECT.md#proposed-post-mvp-delivery-sequence)
(richer box-score and player inputs, more expressive models) builds on it.

## Carry-over items

| Item | Why it carries over | First deliverable | State |
| --- | --- | --- | --- |
| [MM-910](../tasks/MM-910.md) — Prospective record | Phase 1 asked for a separate record of forecasts saved before tipoff. It has two games (December 4), resolved on December 5. | A frozen `prospective-v1` protocol (T−60 decision time, 30 days, MM-902 metrics), three scoring additions to `evaluate`, then a 30-day report. | Draft protocol; deferred. Needs approval for the unattended snapshot job. |
| MM-902-B v2 confirmation | The `mm-902-b-calibration-v2` screen was written after the v1 result was known. The full 2026–27 regular season is its first independent test ([decision](../DECISIONS.md#december-3-2026--mm-902-b-keep-the-model-revise-calibration-measurement)). | One run of the frozen model and the v2 screen on the completed 2026–27 regular season. | Waiting on the season to end in April 2027. |
| MM-911 (proposed) — Schedule-history inputs | Phase 1 planned rest, back-to-back and venue features. MM-901 had no verified as-of schedule history for them, so MM-902 left them out. | An audit of schedule-history sources and publication evidence, then a versioned feature addition if the evidence holds. | Proposed; no task record yet. |

## Exit criteria

Pre-Phase 2 is complete when:

1. The MM-910 30-day report is published, conclusive or not, and a separate
   reviewer has reproduced it from the frozen log.
2. The v2 confirmation has run once on the full 2026–27 season, with the
   result recorded in MM-902-B.
3. MM-911 either adds the schedule-history features through a reviewed,
   versioned contract or records why the evidence isn't good enough.

Model promotion out of "experimental" isn't a Pre-Phase 2 goal. It still
needs MM-902's frozen gates plus enough independent evidence, and the
calibration investigation (season drift, early-season Elo carry-over,
local calibration) belongs to Phase 2.
