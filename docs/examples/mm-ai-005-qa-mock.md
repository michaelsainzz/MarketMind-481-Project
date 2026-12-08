# MarketMind insight quality assurance

- Mode: mock (passed)
- Versions: mm-ai-003.prompt.v1, mm-ai-003.response.v1, mm-ai-003.insight.v1
- Model tag and digest: qwen3.5:9b / aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa
- Model selections and digest are scripted fixtures.
- Sample size: 8
- Sample runs: 16
- Scripted selections: 8
- Statements checked: 283
- Supported: 283
- Unsupported: 0
- Notices checked: 141
- Other failures: 0
- Adverse cases: 30
- Adverse accepted: 0
- Rejections: 12
- Sample fallbacks: 8
- Fallbacks: 19
- Adverse fallback dispositions: 2
- Abstentions: 5
- Blocked: 6
- Cache verified: 5
- Cache hits: 2
- Cache misses: 3

## Declared sample

Model-path fallbacks list all available optional claims when no model selection was accepted.

### replay pregame IND at CLE

- model: llm. Optional claims: contribution (experimental/IND/win_rate_diff_10), contribution (experimental/CLE/point_diff_diff_10).
- template: fallback (disabled). Optional claims: contribution (experimental/IND/win_rate_diff_10), contribution (experimental/CLE/point_diff_diff_10), contribution (experimental/CLE/point_diff_diff_5), contribution (experimental/CLE/win_rate_diff_5), market_comparison (elo/IND), market_comparison (experimental/IND).

### replay final IND at CLE

- model: llm. Optional claims: brier (elo), brier (experimental).
- template: fallback (disabled). Optional claims: brier (elo), brier (experimental), forecast (elo/CLE), forecast (experimental/CLE), model_agreement (CLE).

### live-shifted pregame

- model: llm. Optional claims: contribution (experimental/IND/win_rate_diff_10), contribution (experimental/CLE/point_diff_diff_10).
- template: fallback (disabled). Optional claims: contribution (experimental/IND/win_rate_diff_10), contribution (experimental/CLE/point_diff_diff_10), contribution (experimental/CLE/point_diff_diff_5), contribution (experimental/CLE/win_rate_diff_5), market_comparison (elo/IND), market_comparison (experimental/IND).

### model disagreement

- model: llm. Optional claims: contribution (experimental/IND/win_rate_diff_10), contribution (experimental/CLE/point_diff_diff_10).
- template: fallback (disabled). Optional claims: contribution (experimental/IND/win_rate_diff_10), contribution (experimental/CLE/point_diff_diff_10), contribution (experimental/CLE/point_diff_diff_5), contribution (experimental/CLE/win_rate_diff_5), market_comparison (experimental/IND), market_comparison (elo/CLE).

### exact tie

- model: llm. Optional claims: feature (experimental/elo_home_log_odds), feature (experimental/point_diff_diff_5).
- template: fallback (disabled). Optional claims: feature (experimental/elo_home_log_odds), feature (experimental/point_diff_diff_5), feature (experimental/win_rate_diff_5), feature (experimental/point_diff_diff_10), feature (experimental/win_rate_diff_10), market_comparison (elo/IND), market_comparison (experimental/IND), market_comparison (elo/CLE), market_comparison (experimental/CLE).

### experimental forecast missing

- model: llm. Optional claims: market_comparison (elo/IND).
- template: fallback (disabled). Optional claims: market_comparison (elo/IND).

### contributions withheld

- model: llm. Optional claims: feature (experimental/elo_home_log_odds), feature (experimental/point_diff_diff_5).
- template: fallback (disabled). Optional claims: feature (experimental/elo_home_log_odds), feature (experimental/point_diff_diff_5), feature (experimental/win_rate_diff_5), feature (experimental/point_diff_diff_10), feature (experimental/win_rate_diff_10), market_comparison (elo/IND), market_comparison (experimental/IND).

### imputed inputs

- model: llm. Optional claims: imputed_input (experimental/point_diff_diff_10), imputed_input (experimental/win_rate_diff_10).
- template: fallback (disabled). Optional claims: imputed_input (experimental/point_diff_diff_10), imputed_input (experimental/win_rate_diff_10), contribution (experimental/CLE/point_diff_diff_5), contribution (experimental/CLE/win_rate_diff_5), market_comparison (elo/IND), market_comparison (experimental/IND).

## Readability

Count words with the regex `\b[\w']+\b` on statement text and estimate reading time at 200 wpm. Exclude notices. The length ratio divides model words by template words. Flesch Reading Ease is 206.835 − 1.015 × (words / sentences) − 84.6 × (syllables / words). Count sentence endings from punctuation before whitespace or end of text, with at least one sentence per nonempty statement. Approximate syllables by counting case-insensitive vowel groups [aeiouy] within each word. Coverage counts distinct included core and optional slots against their respective catalog totals. Redundancy is (statements − unique slots) / statements, keyed by claim type, model, team and input.

Tiny sample, one local model, and no human-subject data. The wording is identical for shared statements. Only selection, length and order differ. Flesch is a surface proxy whose score here moves only with which sentences are kept. These results establish neither statistical significance nor better comprehension or clearer LLM prose.

Paired summary across 8 accepted selections. Each summary cell shows the mean [min–max]. A dash indicates an undefined metric.

| Case | Path | Statements | Words | Seconds | Flesch | Core | Extra | Redundancy | Length ratio |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| replay pregame IND at CLE | llm | 8 | 216 | 64.80 | 67.41 | 6/6 | 2/6 | 0.00 | 0.64 |
| replay pregame IND at CLE | template | 12 | 336 | 100.80 | 68.44 | 6/6 | 6/6 | 0.00 | — |
| replay final IND at CLE | llm | 7 | 119 | 35.70 | 81.54 | 5/5 | 2/5 | 0.00 | 0.63 |
| replay final IND at CLE | template | 10 | 189 | 56.70 | 78.39 | 5/5 | 5/5 | 0.00 | — |
| live-shifted pregame | llm | 8 | 216 | 64.80 | 67.41 | 6/6 | 2/6 | 0.00 | 0.64 |
| live-shifted pregame | template | 12 | 336 | 100.80 | 68.44 | 6/6 | 6/6 | 0.00 | — |
| model disagreement | llm | 8 | 224 | 67.20 | 63.62 | 6/6 | 2/6 | 0.00 | 0.65 |
| model disagreement | template | 12 | 344 | 103.20 | 65.98 | 6/6 | 6/6 | 0.00 | — |
| exact tie | llm | 5 | 87 | 26.10 | 74.43 | 3/3 | 2/9 | 0.00 | 0.36 |
| exact tie | template | 12 | 242 | 72.60 | 78.22 | 3/3 | 9/9 | 0.00 | — |
| experimental forecast missing | llm | 3 | 74 | 22.20 | 92.35 | 2/2 | 1/1 | 0.00 | 1.00 |
| experimental forecast missing | template | 3 | 74 | 22.20 | 92.35 | 2/2 | 1/1 | 0.00 | — |
| contributions withheld | llm | 7 | 149 | 44.70 | 75.91 | 5/5 | 2/7 | 0.00 | 0.59 |
| contributions withheld | template | 12 | 254 | 76.20 | 76.48 | 5/5 | 7/7 | 0.00 | — |
| imputed inputs | llm | 8 | 206 | 61.80 | 66.64 | 6/6 | 2/6 | 0.00 | 0.63 |
| imputed inputs | template | 12 | 326 | 97.80 | 68.32 | 6/6 | 6/6 | 0.00 | — |
| Summary | model | 6.75 [3.00–8.00] | 161.38 [74.00–224.00] | 48.41 [22.20–67.20] | 73.66 [63.62–92.35] | 1.00 [1.00–1.00] | 0.41 [0.22–1.00] | 0.00 [0.00–0.00] | 0.64 [0.36–1.00] |
| Summary | template | 10.62 [3.00–12.00] | 262.62 [74.00–344.00] | 78.79 [22.20–103.20] | 74.58 [65.98–92.35] | 1.00 [1.00–1.00] | 1.00 [1.00–1.00] | 0.00 [0.00–0.00] | — |

## Adverse cases

| Case | Outcome | Reason |
| --- | --- | --- |
| malformed JSON | rejected | invalid_json |
| fabricated claim | rejected | rejected.unsupported_claim |
| wrong value | rejected | rejected.value_mismatch |
| wrong sign | rejected | rejected.value_mismatch |
| wrong team | rejected | rejected.team_mismatch |
| unknown evidence ID | rejected | rejected.unknown_evidence_id |
| extra free text | rejected | rejected.unexpected_fields |
| duplicate claim | rejected | rejected.duplicate_claim |
| too many claims | rejected | rejected.claim_count |
| timeout | fallback | timeout |
| configured local model missing | fallback | model_missing |
| wrong-game NBA result | abstained | No verified NBA final is available for this game yet, so there is no recap. |
| missing saved snapshot | abstained | No valid saved pregame evidence for this game. |
| unavailable final | abstained | No verified NBA final is available for this game yet, so there is no recap. |
| future final | abstained | The NBA final's observation time is in the future, so there is no recap. |
| cross-game final envelope | rejected | the final does not belong to this snapshot: the snapshot is invalid: the final does not match its saved snapshot |
| late input | rejected | NBA history was observed after the forecast cutoff |
| save at tipoff | blocked | it is now at or after tipoff; no new pregame snapshot is saved |
| save after tipoff | blocked | it is now at or after tipoff; no new pregame snapshot is saved |
| wrong game at live save | blocked | the current game does not match the snapshot |
| NBA status started | blocked | No pregame evidence was saved, so nothing was generated: the game is no longer scheduled; no new pregame snapshot is saved. |
| stale quote | blocked | quote_stale |
| inactive quote | blocked | no_active_ask |
| wrong YES contract | rejected | an ask does not belong to this game's Kalshi contract |
| cache hit | cache_verified | cached LLM insight reused without a request |
| second display rerun | cache_verified | cached LLM insight reused without a request |
| evidence cache invalidation | cache_verified | lookup missed for changed key |
| model cache invalidation | cache_verified | lookup missed for changed key |
| prompt-version cache invalidation | cache_verified | lookup missed for changed key |
| cached final observed in the future | abstained | The NBA final's observation time is in the future, so there is no recap. |
