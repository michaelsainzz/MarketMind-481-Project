# MarketMind insight quality assurance

- Mode: ollama (passed)
- Versions: mm-ai-003.prompt.v1, mm-ai-003.response.v1, mm-ai-003.insight.v1
- Model tag and digest: qwen3.5:9b / d63f830f28d515fefea546f213fca7a75e9dd5176ef51a6deabc952d1c99a911
- Sample size: 8
- Sample runs: 16
- LLM outputs: 8
- Statements checked: 297
- Supported: 297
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

- model: llm, 19.945554 s (ollama dashboard), 19.93 s (model request). Optional claims: contribution (experimental/IND/win_rate_diff_10), contribution (experimental/CLE/point_diff_diff_10), market_comparison (elo/IND), market_comparison (experimental/IND).
- template: fallback (disabled), 0.001588 s (template dashboard). Optional claims: contribution (experimental/IND/win_rate_diff_10), contribution (experimental/CLE/point_diff_diff_10), contribution (experimental/CLE/point_diff_diff_5), contribution (experimental/CLE/win_rate_diff_5), market_comparison (elo/IND), market_comparison (experimental/IND).

### replay final IND at CLE

- model: llm, 10.399628 s (ollama dashboard), 10.36 s (model request). Optional claims: brier (elo), brier (experimental), forecast (elo/CLE), forecast (experimental/CLE).
- template: fallback (disabled), 0.006792 s (template dashboard). Optional claims: brier (elo), brier (experimental), forecast (elo/CLE), forecast (experimental/CLE), model_agreement (CLE).

### live-shifted pregame

- model: llm, 12.309089 s (ollama dashboard), 12.28 s (model request). Optional claims: contribution (experimental/IND/win_rate_diff_10), contribution (experimental/CLE/point_diff_diff_10), market_comparison (elo/IND), market_comparison (experimental/IND).
- template: fallback (disabled), 0.004572 s (template dashboard). Optional claims: contribution (experimental/IND/win_rate_diff_10), contribution (experimental/CLE/point_diff_diff_10), contribution (experimental/CLE/point_diff_diff_5), contribution (experimental/CLE/win_rate_diff_5), market_comparison (elo/IND), market_comparison (experimental/IND).

### model disagreement

- model: llm, 13.864026 s (ollama dashboard), 13.84 s (model request). Optional claims: market_comparison (elo/CLE), market_comparison (experimental/IND), contribution (experimental/IND/win_rate_diff_10), contribution (experimental/CLE/point_diff_diff_10).
- template: fallback (disabled), 0.003886 s (template dashboard). Optional claims: contribution (experimental/IND/win_rate_diff_10), contribution (experimental/CLE/point_diff_diff_10), contribution (experimental/CLE/point_diff_diff_5), contribution (experimental/CLE/win_rate_diff_5), market_comparison (experimental/IND), market_comparison (elo/CLE).

### exact tie

- model: llm, 11.708277 s (ollama dashboard), 11.69 s (model request). Optional claims: feature (experimental/elo_home_log_odds), feature (experimental/point_diff_diff_10), market_comparison (elo/IND), market_comparison (experimental/CLE).
- template: fallback (disabled), 0.002371 s (template dashboard). Optional claims: feature (experimental/elo_home_log_odds), feature (experimental/point_diff_diff_5), feature (experimental/win_rate_diff_5), feature (experimental/point_diff_diff_10), feature (experimental/win_rate_diff_10), market_comparison (elo/IND), market_comparison (experimental/IND), market_comparison (elo/CLE), market_comparison (experimental/CLE).

### experimental forecast missing

- model: llm, 3.650951 s (ollama dashboard), 3.64 s (model request). Optional claims: market_comparison (elo/IND).
- template: fallback (disabled), 0.002264 s (template dashboard). Optional claims: market_comparison (elo/IND).

### contributions withheld

- model: llm, 12.228986 s (ollama dashboard), 12.21 s (model request). Optional claims: feature (experimental/elo_home_log_odds), feature (experimental/point_diff_diff_10), market_comparison (elo/IND), market_comparison (experimental/IND).
- template: fallback (disabled), 0.002765 s (template dashboard). Optional claims: feature (experimental/elo_home_log_odds), feature (experimental/point_diff_diff_5), feature (experimental/win_rate_diff_5), feature (experimental/point_diff_diff_10), feature (experimental/win_rate_diff_10), market_comparison (elo/IND), market_comparison (experimental/IND).

### imputed inputs

- model: llm, 12.403043 s (ollama dashboard), 12.39 s (model request). Optional claims: contribution (experimental/CLE/point_diff_diff_5), contribution (experimental/CLE/win_rate_diff_5), market_comparison (elo/IND), market_comparison (experimental/IND).
- template: fallback (disabled), 0.004081 s (template dashboard). Optional claims: imputed_input (experimental/point_diff_diff_10), imputed_input (experimental/win_rate_diff_10), contribution (experimental/CLE/point_diff_diff_5), contribution (experimental/CLE/win_rate_diff_5), market_comparison (elo/IND), market_comparison (experimental/IND).

## Readability

Count words with the regex `\b[\w']+\b` on statement text and estimate reading time at 200 wpm. Exclude notices. The length ratio divides model words by template words. Flesch Reading Ease is 206.835 − 1.015 × (words / sentences) − 84.6 × (syllables / words). Count sentence endings from punctuation before whitespace or end of text, with at least one sentence per nonempty statement. Approximate syllables by counting case-insensitive vowel groups [aeiouy] within each word. Coverage counts distinct included core and optional slots against their respective catalog totals. Redundancy is (statements − unique slots) / statements, keyed by claim type, model, team and input.

Tiny sample, one local model, and no human-subject data. The wording is identical for shared statements. Only selection, length and order differ. Flesch is a surface proxy whose score here moves only with which sentences are kept. These results establish neither statistical significance nor better comprehension or clearer LLM prose.

Paired summary across 8 accepted selections. Each summary cell shows the mean [min–max]. A dash indicates an undefined metric.

| Case | Path | Statements | Words | Seconds | Flesch | Core | Extra | Redundancy | Length ratio |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| replay pregame IND at CLE | llm | 10 | 266 | 79.80 | 72.42 | 6/6 | 4/6 | 0.00 | 0.79 |
| replay pregame IND at CLE | template | 12 | 336 | 100.80 | 68.44 | 6/6 | 6/6 | 0.00 | — |
| replay final IND at CLE | llm | 9 | 173 | 51.90 | 81.20 | 5/5 | 4/5 | 0.00 | 0.92 |
| replay final IND at CLE | template | 10 | 189 | 56.70 | 78.39 | 5/5 | 5/5 | 0.00 | — |
| live-shifted pregame | llm | 10 | 266 | 79.80 | 72.42 | 6/6 | 4/6 | 0.00 | 0.79 |
| live-shifted pregame | template | 12 | 336 | 100.80 | 68.44 | 6/6 | 6/6 | 0.00 | — |
| model disagreement | llm | 10 | 274 | 82.20 | 69.33 | 6/6 | 4/6 | 0.00 | 0.80 |
| model disagreement | template | 12 | 344 | 103.20 | 65.98 | 6/6 | 6/6 | 0.00 | — |
| exact tie | llm | 7 | 137 | 41.10 | 79.61 | 3/3 | 4/9 | 0.00 | 0.57 |
| exact tie | template | 12 | 242 | 72.60 | 78.22 | 3/3 | 9/9 | 0.00 | — |
| experimental forecast missing | llm | 3 | 74 | 22.20 | 92.35 | 2/2 | 1/1 | 0.00 | 1.00 |
| experimental forecast missing | template | 3 | 74 | 22.20 | 92.35 | 2/2 | 1/1 | 0.00 | — |
| contributions withheld | llm | 9 | 199 | 59.70 | 79.49 | 5/5 | 4/7 | 0.00 | 0.78 |
| contributions withheld | template | 12 | 254 | 76.20 | 76.48 | 5/5 | 7/7 | 0.00 | — |
| imputed inputs | llm | 10 | 268 | 80.40 | 72.50 | 6/6 | 4/6 | 0.00 | 0.82 |
| imputed inputs | template | 12 | 326 | 97.80 | 68.32 | 6/6 | 6/6 | 0.00 | — |
| Summary | model | 8.50 [3.00–10.00] | 207.12 [74.00–274.00] | 62.14 [22.20–82.20] | 77.42 [69.33–92.35] | 1.00 [1.00–1.00] | 0.69 [0.44–1.00] | 0.00 [0.00–0.00] | 0.81 [0.57–1.00] |
| Summary | template | 10.62 [3.00–12.00] | 262.62 [74.00–344.00] | 78.79 [22.20–103.20] | 74.58 [65.98–92.35] | 1.00 [1.00–1.00] | 1.00 [1.00–1.00] | 0.00 [0.00–0.00] | — |

## Adverse cases

| Case | Outcome | Reason | Mock seconds |
| --- | --- | --- | ---: |
| malformed JSON | rejected | invalid_json | 0.010392 |
| fabricated claim | rejected | rejected.unsupported_claim | 0.002742 |
| wrong value | rejected | rejected.value_mismatch | 0.001972 |
| wrong sign | rejected | rejected.value_mismatch | 0.001892 |
| wrong team | rejected | rejected.team_mismatch | 0.001658 |
| unknown evidence ID | rejected | rejected.unknown_evidence_id | 0.001850 |
| extra free text | rejected | rejected.unexpected_fields | 0.001624 |
| duplicate claim | rejected | rejected.duplicate_claim | 0.001527 |
| too many claims | rejected | rejected.claim_count | 0.003045 |
| timeout | fallback | timeout | 0.001342 |
| configured local model missing | fallback | model_missing | 0.001232 |
| wrong-game NBA result | abstained | No verified NBA final is available for this game yet, so there is no recap. | 0.000937 |
| missing saved snapshot | abstained | No valid saved pregame evidence for this game. | 0.000022 |
| unavailable final | abstained | No verified NBA final is available for this game yet, so there is no recap. | 0.000562 |
| future final | abstained | The NBA final's observation time is in the future, so there is no recap. | 0.000566 |
| cross-game final envelope | rejected | the final does not belong to this snapshot: the snapshot is invalid: the final does not match its saved snapshot | 0.000314 |
| late input | rejected | NBA history was observed after the forecast cutoff | 0.000007 |
| save at tipoff | blocked | it is now at or after tipoff; no new pregame snapshot is saved | 0.000167 |
| save after tipoff | blocked | it is now at or after tipoff; no new pregame snapshot is saved | 0.000158 |
| wrong game at live save | blocked | the current game does not match the snapshot | 0.000162 |
| NBA status started | blocked | No pregame evidence was saved, so nothing was generated: the game is no longer scheduled; no new pregame snapshot is saved. | 0.000373 |
| stale quote | blocked | quote_stale | 0.001739 |
| inactive quote | blocked | no_active_ask | 0.002305 |
| wrong YES contract | rejected | an ask does not belong to this game's Kalshi contract | 0.000059 |
| cache hit | cache_verified | cached LLM insight reused without a request | 0.001114 |
| second display rerun | cache_verified | cached LLM insight reused without a request | 0.000815 |
| evidence cache invalidation | cache_verified | lookup missed for changed key | 0.000369 |
| model cache invalidation | cache_verified | lookup missed for changed key | 0.000369 |
| prompt-version cache invalidation | cache_verified | lookup missed for changed key | 0.000364 |
| cached final observed in the future | abstained | The NBA final's observation time is in the future, so there is no recap. | 0.000810 |
