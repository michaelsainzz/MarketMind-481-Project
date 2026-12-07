# MM-AI-002 — Game context builder

[Phase 1.5 plan and shared acceptance criteria](../product/PHASE-1-5.md)

| Owner | Priority | State | Rough effort | Dependencies |
| --- | --- | --- | --- | --- |
| Michael Sainz | P0 | Accepted by separate Codex review; awaiting merge (PR [#33](https://github.com/michaelsainzz/MarketMind-481-Project/pull/33)) | 45–60 min | NBA-003, NBA-006 and MM-908 |

## Codex assignment

Aggregate Elo, experimental logistic forecasts, eligible market prices and available feature contributions into versioned JSON. Build the immutable evidence record and the snapshot save/load path shared by the CLI and dashboard. Preserve game identity, mode, model versions, cutoffs, source times, units and missing reasons. Resolve a saved prediction against a verified NBA final.

## Acceptance checks

Use fixtures to prove that pregame JSON excludes final and in-game facts. Check feature contributions against the frozen model’s transformed inputs and logit, including imputation. Verify quote eligibility, legacy rows, replay labels, late or mismatched results, atomic persistence and stable snapshot selection against the phase contract.

## Handoff for MM-AI-003 and MM-AI-004

`marketmind_dashboard/game_context.py`, standard library only, no new dependency:

```python
from marketmind_dashboard import game_context as gc

record = gc.build_pregame(matchup, mode="live", recorded_at=now,
                          experimental=pilot, experimental_issue=issue,
                          frozen=frozen, decision_time=None)   # raises gc.ContextError
path = gc.save_snapshot(gc.DEFAULT_CONTEXT_DIR, record, now=utc_now(), current_game=game)
records, skipped = gc.saved_snapshots(root, game_id, "live")   # unreadable files are skipped, counted
chosen = gc.select_snapshot(records, game_id=game_id, mode="live")   # or None
final, reason = gc.resolve_final(chosen, schedule.games)          # (None, reason) if unresolved
gc.save_final(root, final)
legacy = gc.from_observation(observation_row)                      # limited summary
block, reason = gc.verified_contributions(chosen)                   # use this, not envelope["contributions"]
```

- `ContextRecord` holds the canonical bytes (sorted keys, compact, ASCII, no NaN) and their SHA-256. `record.envelope` returns a fresh `dict`, so callers cannot change the evidence. The snapshot hash is the cache key MM-AI-004 needs; a final record carries `pregame_sha256` and its own hash.
- Envelope schema `mm-ai-002.game-context.v1`, top-level keys fixed: `schema_version, kind, mode, provenance, prospective, record_source, recorded_at, decision_time, game, history, market, forecasts, features, contributions, model_gap, quotes, edges, missing`. Final schema `mm-ai-002.game-final.v1`.
- Stable evidence IDs: `game`, `history`, `market`, `forecast.elo`, `forecast.experimental`, `feature.experimental.<input>`, `contributions.experimental`, `contribution.experimental.<input>`, `comparison.model_gap`, `quote.<TEAM>`, `edge.<model>.<TEAM>`, `missing.<field>`; final: `final`, `result.<model>`.
- Units are explicit: probabilities as exact decimal strings, asks as decimal strings in `cents`, edges and model gap in `percentage_points` (`before_fees_and_slippage`), features in `home_log_odds`, `points_per_game` or `win_rate_fraction`, contributions in `home_log_odds`.
- Missing reasons are closed codes with plain-English text in `gc.REASONS` (for the deterministic fallback). No provider prose, contract text, scores or in-game status enters a pregame envelope. Team names come from a canonical tricode table (`gc.TEAM_NAMES`), never from feed text.
- `verified_contributions(record)` returns `(block, None)` only when the reviewed freeze reproduces the saved contributions from the saved inputs; otherwise `(None, reason)` (`experimental_model_not_loaded`, `contribution_check_failed`, or the reason the record carries). A record still loads without the freeze.
- Every builder returns a record that already passed `validate`.

## Contract as implemented

- **Pregame gate.** Only a scheduled game whose NBA matchup was observed before tipoff. Live: `recorded_at` strictly before tipoff, every forecast cutoff and the matchup observation at or before `recorded_at`, NBA history observed at or before the cutoff. Otherwise `ContextError`, and nothing is built. Replay is `historical_backtest`, `prospective: false`, with history labeled `reconstructed_backtest` (the documented later capture).
- **Forecasts.** Elo must be `nba-elo-v1`. The experimental forecast must be the reviewed freeze and share Elo's cutoff and history source. A missing model is a coded reason, never a value. At least one forecast is required.
- **Contributions.** For each MM-902 input, `coefficient × (value − mean) / scale` on the frozen transform; a missing input is imputed at the training mean, so its standardized value and contribution are exactly 0 and it is labeled `imputed`. The block is kept only if `sigmoid(intercept + Σ)` rounded to 8 places equals the served probability; otherwise it is withheld with `contribution_check_failed`. Elo has no breakdown (`elo_ratings_not_captured`). Contributions are signed home log-odds, not causal effects or percentage-point changes.
- **Quotes.** Eligibility is `market_comparison.compare` at the decision time (live: `recorded_at`; replay: the stored decision time or `replay_comparison_time`; an invalid stored replay time withholds every comparison with `decision_time_invalid`). Each ask must be this game's contract: the ticker is `<event>-<team>` and the event names the schedule date and both teams. An ask observed after the decision time is dropped. A visible ask that fails a check is `historical_only` with its reason and produces no edge. Observation-log asks are always `historical_only` (`quote_status_not_logged`), checked one by one, so a valid one-sided ask is kept.
- **Sources.** Only the exact NBA scoreboard or schedule endpoints and Kalshi public event endpoints are accepted, stored without query, fragment, credentials or port.
- **Legacy rows.** `from_observation` keeps only fields the row proves: no feature values or contributions, no team names, no edges. A row whose forecast lacks its history observation time cannot back an as-of explanation and is refused.
- **Store.** `<root>/<game_id>/<mode>/<sha256>.json`, written to a temporary file in the same directory, fsynced and renamed (files are owner-only); the default root `data/private/game-context` is already ignored. Saving the same record again is a no-op. Game IDs, modes and hashes are validated before forming a path, and symbolic links below the root are refused. A live save always rechecks tipoff and status against the clock.
- **Validation.** Loading recomputes the hash and then the evidence itself: every nested key set, fixed labels, versions and freeze per model, team names, endpoints, timestamp order, favorites, feature availability, contributions (re-applying the reviewed freeze when available), the model gap, each ask's contract, timing window and age, and every edge against its forecast and ask with `cutoff ≤ decision < tipoff`. Malformed values raise `ContextError`, so a scan skips the file.
- **Selection.** Per game and mode: latest forecast cutoff, then the most complete evidence (forecasts, verified contributions, comparable asks, asks), then the lowest hash. One snapshot is returned whole; rows and cutoffs are never mixed.
- **Final.** Join by official game ID among NBA final records. Unresolved with a reason when no final exists (`final_not_available`), two different finals exist (`final_ambiguous`), teams or schedule date differ, the score is missing or tied, the final was observed at or before tipoff or after the resolution clock, or its source is not an NBA endpoint. Each saved forecast gets favorite correctness (`null` for an exact 50% tie), the winner's probability and the Brier error at its saved cutoff. The final is saved only beside its existing snapshot, and on save and load its winner, timing and result rows are re-derived from that snapshot. The pregame envelope is not changed.
- **CLI.** `snapshot --context-dir DIR` also saves each eligible game's envelope (live saves recheck tipoff against the clock); without the flag nothing changes. `context --game ID --mode replay|live [--schedule-file F | --resolve]` prints the selected snapshot and, if a final verifies, saves it. The observation CSV format is unchanged.

## Reproducible example (offline, saved Dec 1 replay)

```sh
python -m marketmind_dashboard.cli snapshot --replay --log /tmp/mm/obs.csv --context-dir /tmp/mm/ctx
python -m marketmind_dashboard.cli context --game 0022600319 --mode replay --context-dir /tmp/mm/ctx \
    --schedule-file docs/examples/nba-results-2026-12-01.json
```

Result on December 7, 2026 at the accepted revision (bundled reviewed freeze `58b2c748765ce3b8`): Elo CLE 0.64378516 and experimental CLE 0.59712253 at cutoff 2026-12-01T22:54:59Z; IND 47¢ and CLE 55¢ asks both `comparable` (1 s old); `verified_contributions` returns the block (`reproduced`); only missing reason `elo_ratings_not_captured`; 5,372 canonical bytes. Final: IND 124 – CLE 107, winner IND. Both models favored CLE, so `favorite_correct` is false for both; Brier error 0.4145 (Elo) and 0.3566 (experimental). One game is an example, not evidence of accuracy. The snapshot hash includes `recorded_at`, so each run writes a new file.

## Task record

- Task ID / issue / PR: MM-AI-002 / PR [#33](https://github.com/michaelsainzz/MarketMind-481-Project/pull/33)
- Human owner: Michael Sainz
- Goal: the immutable pregame evidence record, its snapshot store and final resolution for the recap generator.
- Acceptance criteria (declared before coding): the acceptance checks above, read against contract steps 1–3 of the [Phase 1.5 plan](../product/PHASE-1-5.md).
- Tool / model / version / settings: Claude Code, Claude Opus 5.5 (implementation); Codex CLI (separate review), model as configured locally (unknown).
- Starting commit: e47defb (main after PR #31); rebased onto 32ea53d (PR #32 merged) before opening the PR.
- Assigned branch / worktree: `feat/mm-ai-002-game-context`, worktree `MarketMind-mm-ai-002`.
- Scope and constraints: no dashboard changes (MM-AI-004), no prompts or LLM calls (MM-AI-003), no CSV format change, no network in tests, no new dependency. Did not depend on MM-AI-001.
- Start / end time: 2026-12-07 13:58 to 14:35 PST.
- Elapsed / human review time: about 40 minutes of agent time including eight Codex review rounds (planning estimate 45–60 min); human review pending.
- Human interventions and corrections: none.
- Changes: `marketmind_dashboard/game_context.py` (new, about 1,100 lines), `marketmind_dashboard/cli.py` (`snapshot --context-dir`, `context` command; replay snapshot now reads the stored decision time via `load_replay_bundle`), `tests/test_mm_ai_002_game_context.py` (new), this record, STATUS, BACKLOG, PHASE-1-5 and DECISIONS.
- Checks actually run, exit status, evidence (project venv, Python 3.11): `python -m unittest tests.test_mm_ai_002_game_context` 56/56 OK; `python -m unittest discover -s tests` 429/429 OK after rebasing onto 32ea53d (333/333 before); `python scripts/check_repo.py` PASS; `git diff --check` clean; the reproducible example above, exit 0. Each test was watched failing before its fix; deliberate code mutations of the gates (tipoff, history order, contribution check, imputed flag, quote eligibility, hash, nested whitelist, live clock, late asks, final source and binding, edge recompute, logit sum, timing window, symlinks, endpoints, contract team and event, freeze recompute, withholding) each failed the focused suite. The reviewed code is byte-identical before and after the rebase.
- Independent reviewer and findings: Codex CLI, `codex exec -s read-only`, eight rounds. Round 1 (REQUEST CHANGES): nested whitelist, final path traversal, provider labels/URLs, live timing and future asks, invalid replay decision time, final provenance. Round 2: value-level validation, symlinked store, endpoint paths, closed late ask, malformed-value scan abort. Round 3: contract/team binding, contradictory final, contributions vs raw values. Round 4: stored edges at tipoff, freeze-missing lockout. Round 5: withheld-contribution reason. Round 6: legacy ask from another game, legacy feature reason. Round 7: one-sided legacy asks. Round 8: **ACCEPT** at 0f40122, no findings. All findings were fixed with regression tests. Codex's sandbox could not create temporary directories, so it ran 35 of 56 focused tests; persistence and the full suite were verified by the implementer only.
- Rework cycles / first-candidate accepted: 7 rework cycles; first candidate not accepted.
- Outcome: accepted by separate review; awaiting Michael's merge decision.
- Cost / tokens: unknown.
- Final commit / PR: reviewed code at 0f40122 (rebased as 67b15d4); PR [#33](https://github.com/michaelsainzz/MarketMind-481-Project/pull/33).
- Limitations / next step: Elo ratings are not captured, so Elo has no input breakdown. Validation trusts the bundled freeze and the matcher's earlier team/rule checks; it cannot re-prove values that were never saved (for example the raw schedule behind the features). The tricode table needs an edit if the league adds or renames a team. Replay snapshots differ only by `recorded_at` from run to run, which is intended (each save is its own record) but grows the directory; MM-AI-004 owns cache size and retention. Real live-slate snapshots were not exercised against the network in this task (tests shift the saved replay in time). Next: MM-AI-003 consumes `record.envelope` and evidence IDs with the MM-AI-001 client.
