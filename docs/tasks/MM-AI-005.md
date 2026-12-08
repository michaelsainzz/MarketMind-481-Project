# MM-AI-005 — Quality assurance

- **Task ID / issue / PR** — MM-AI-005, assigned in the [Phase 1.5 plan](../product/PHASE-1-5.md). [PR #37](https://github.com/michaelsainzz/MarketMind-481-Project/pull/37).
- **Human owner** — Michael Sainz.
- **State** — Complete — merged in [PR #37](https://github.com/michaelsainzz/MarketMind-481-Project/pull/37) after separate review (Gemini via agy).
- **Goal** — Audit the integrated dashboard's saved pregame insights and final recaps, verify supported claims and failure behavior, and compare the readability of selected statements with the full template.
- **Acceptance criteria** — Trace displayed claims to evidence and independently recompute numeric values. Require zero unsupported accepted factual claims. Check wrong games, late observations, stale quotes, missing data or model, invalid output, timeouts and cache behavior. Report denominators, dispositions, latency and paired readability for mock and real sample paths. Publish reproducible, public-data examples and obtain separate review before acceptance.
- **Tool / model / version / settings** — Codex implemented the QA harness and this evidence pass. Claude coordinated and executed both real runs. Gemini via agy supplied the readability method. Exact coding-agent models and versions are unknown. QA used Python 3.11.4 with the project dashboard environment (Streamlit 1.67.0). The report records prompt `mm-ai-003.prompt.v1`, response `mm-ai-003.response.v1`, and insight `mm-ai-003.insight.v1`. Real inference used Ollama 0.40.21 with `qwen3.5:9b`, digest `d63f830f28d515fefea546f213fca7a75e9dd5176ef51a6deabc952d1c99a911`, on an Apple M4 with 16 GB RAM.
- **Starting commit** — `0e843eb`.
- **Assigned branch / worktree** — `feat/mm-ai-005-quality-assurance`, worktree `MarketMind-mm-ai-005`.
- **Scope and constraints** — Bundled public NBA/Kalshi replay, reviewed experimental freeze and synthetic variants. Read-only evidence, no forecast-skill evaluation, and no commits in this pass. The Markdown artifacts contain public-fixture summaries, synthetic labels, model metadata and case dispositions. The saved source report and published renderings were checked for credentials, private paths and contact information.
- **Start / end time** — December 7, 2026, about 21:40–22:10 PST.
- **Elapsed / human review time** — About 30 min of agent time (30–60 min estimated). Human review pending.
- **Human interventions and corrections** — The second-pass brief requested a readability comparison, public evidence artifacts, and consistent review status, and a final evidence correction. Claude supplied the real-run and review evidence.
- **Changes** — Added the independent checker, declared QA cases and JSON/Markdown reports. The audit checks evidence bindings and visible text against saved forecasts, quotes, inputs, coefficients and finals. The readability pass adds per-case metrics, paired summaries, a hand-computed regression test, and a saved-report rendering path.

## Defects found and fixed

1. Recap winner-probability and Brier claims omitted the raw saved forecast evidence ID. Both now cite the forecast row alongside the result and grading rows.
2. During a results-feed outage, a saved final could be reused before its observation time. The recap now withholds it when the requested as-of time precedes that observation.

## Declared sample and adverse coverage

The eight paired cases were the IND at CLE replay pregame and replay final, a live-shifted pregame, model disagreement, an exact tie, a missing experimental forecast, withheld contributions and imputed inputs. The two run artifacts give each case's disposition, selections and metrics.

The final mock and Ollama runs each cover 30 scripted adverse cases.

| Disposition | Mock | Ollama Run 2 | Cases |
| --- | ---: | ---: | --- |
| Rejected | 12/30 | 12/30 | Malformed JSON, fabricated claim, wrong value, wrong sign, wrong team, unknown evidence ID, extra free text, duplicate claim, too many claims, cross-game final envelope, wrong YES contract, late input |
| Fallback | 2/30 | 2/30 | Timeout, configured local model missing |
| Abstained | 5/30 | 5/30 | Wrong-game NBA result, missing saved snapshot, unavailable final, future final, cached final observed in the future |
| Blocked | 6/30 | 6/30 | Save at tipoff, save after tipoff, wrong game at live save, NBA status started, stale quote, inactive quote |
| Cache verified | 5/30 | 5/30 | Cache hit, second display rerun, evidence cache invalidation, model cache invalidation, prompt-version cache invalidation |
| Unexpected acceptance | 0/30 | 0/30 | Zero |

The late-input fixture sets both live forecast history observations one second after the shared cutoff. The MM-AI-002 context builder rejected it with “NBA history was observed after the forecast cutoff.”

The cache cases produced 2 hits and 3 misses out of 5. Each final run had 19 fallback outputs, including 8 explicit template runs, 9 after response rejection and 2 after timeout or missing model. Statement and notice totals include returned outputs from both sample paths and the adverse cases.

## Scripted mock results

Eight of eight scripted selections were accepted across 16 paired sample outputs. The audit supported 283/283 statements and 141/141 notices, with zero unsupported statements and zero other findings. Adverse acceptance was 0/30. The saved artifact omits latency to support byte-for-byte regeneration. The default CLI reports labeled mock timing. [Mock report](../examples/mm-ai-005-qa-mock.md)

## Real local results

Claude ran both samples outside the sandbox on December 7, 2026. Both exited 0 with 8/8 sample selections accepted, 297/297 statements supported and 141/141 notices checked. The pick count matched across runs for each case.

| Run | Harness | Start (PST) | Wall time | Adverse accepted | Sample latency |
| --- | --- | --- | --- | --- | --- |
| 1 | Initial | About 21:45 | 1 min 43 s | 0/29 | 26.2 s cold, then 4.0–13.8 s |
| 2 | Final, after follow-up | 21:59 | 97 s | 0/30 | 19.9 s first, then 3.7–13.9 s |

The published report renders Run 2 directly from `tmp/mm-ai-005-llm-final.json` and includes the late-input case. [Real run report](../examples/mm-ai-005-qa-llm.md)

## Readability comparison

Values are means [min–max] across eight paired cases in each run. Coverage and redundancy are fractions. Reading time uses 200 words per minute. Per-case counts and method are in both artifacts.

| Metric | Scripted selection | Ollama selection | Full template, both runs |
| --- | ---: | ---: | ---: |
| Statements | 6.75 [3–8] | 8.50 [3–10] | 10.62 [3–12] |
| Words | 161.38 [74–224] | 207.12 [74–274] | 262.62 [74–344] |
| Reading seconds | 48.41 [22.20–67.20] | 62.14 [22.20–82.20] | 78.79 [22.20–103.20] |
| Length ratio | 0.64 [0.36–1.00] | 0.81 [0.57–1.00] | Reference |
| Flesch Reading Ease | 73.66 [63.62–92.35] | 77.42 [69.33–92.35] | 74.58 [65.98–92.35] |
| Core coverage | 1.00 [1.00–1.00] | 1.00 [1.00–1.00] | 1.00 [1.00–1.00] |
| Extra coverage | 0.41 [0.22–1.00] | 0.69 [0.44–1.00] | 1.00 [1.00–1.00] |
| Redundancy | 0.00 [0.00–0.00] | 0.00 [0.00–0.00] | 0.00 [0.00–0.00] |

This is a tiny sample with one local model and no human-subject data. Shared statements use identical wording. Only selection, length and order differ. Flesch is a surface proxy and moves here only with which sentences are kept. The comparison establishes neither statistical significance nor better comprehension or clearer LLM prose.

## Checks actually run

Codex ran these sandboxed checks using Python 3.11 with `TMPDIR="$PWD/tmp"`.

| Command | Exit and evidence |
| --- | --- |
| `python -m unittest tests.test_mm_ai_005_quality -v` | 0. All 10 tests passed, including metric math and pairing. |
| `python -m unittest discover -s tests` | 1. Of 514 tests, 28 existing real-transport tests were blocked by sandbox socket-bind permissions. |
| Same discovery excluding `RealTransportTest` and `RealTransportHttp11Test` | 0. All 486 remaining tests passed. |
| `python scripts/check_repo.py` | 0. Repository foundation checks passed. |
| `git diff --check` | 0. No whitespace errors. |
| `python -m marketmind_dashboard.insight_qa` | 0. Mock report passed. |
| Mock artifact regeneration and `cmp` | 0. Byte-for-byte match after omitting timings. |
| Initial saved real report conversion to Markdown and JSON | 0. Recovered metrics for all eight cases. |
| Claude’s two unrestricted Ollama runs | Both exited 0. Sample and adverse results are above. |

```sh
export TMPDIR="$PWD/tmp"
python -m marketmind_dashboard.insight_qa --omit-latency --out docs/examples/mm-ai-005-qa-mock.md
python -m marketmind_dashboard.insight_qa --json --out tmp/mm-ai-005-mock.json
MARKETMIND_LLM_ENABLED=true python -m marketmind_dashboard.insight_qa --llm --json --out tmp/mm-ai-005-llm-final.json
python -m marketmind_dashboard.insight_qa --from-json tmp/mm-ai-005-llm-final.json --out docs/examples/mm-ai-005-qa-llm.md
```

Claude’s unrestricted checks passed. `python -m unittest discover -s tests` passed 514/514, `python scripts/check_repo.py` passed, and `git diff --check` was clean.

## Reviewer follow-up checks

Codex ran these checks in the sandbox using Python 3.11.4 with `TMPDIR="$PWD/tmp"`.

| Command | Exit and evidence |
| --- | --- |
| `python -m unittest tests.test_mm_ai_005_quality -v` | 0. All 10 passed, including the late-input disposition, cache counts and Markdown failure spacing. |
| `python -m unittest discover -s tests` | 1. Ran 514 tests. The 28 real-transport errors were sandbox socket-bind permission errors. |
| `python scripts/check_repo.py` | 0. Foundation checks passed. |
| `git diff --check` | 0. No whitespace errors. |
| `python -m marketmind_dashboard.insight_qa` | 0. Mock report passed with 30 adverse cases and zero unexpected acceptances. |

## Review and handoff

- **Independent reviewer and findings** — Gemini via agy returned ACCEPT for `dbc8d39` with no blockers. Claude provided the full integrated diff because agy headless mode cannot run commands. The follow-up implemented all three suggestions: cache dispositions, a late-history input case, and Markdown spacing. agy re-reviewed the follow-up code diff and returned ACCEPT with no findings. Claude and Codex supplied the test and run evidence.
- **Rework cycles / first-candidate accepted** — One follow-up. The first candidate was accepted with suggestions.
- **Outcome** — Accepted by separate review (Gemini via agy, two rounds); merged with Michael's approval. Human review of the evidence pending.
- **Cost / tokens** — Unknown.
- **Final commit / PR** — reviewed code at 47705ae (follow-up re-reviewed); [PR #37](https://github.com/michaelsainzz/MarketMind-481-Project/pull/37).
- **Limitations / next step** — The real runs cover the declared fixture sample. Claude will record the final revision and PR when opened.

## Orchestration evidence

- **Coordinating PM and parent task/story** — Claude coordinated MM-AI-005 for the Phase 1.5 recap and insight generator. Michael Sainz owns the task.
- **Specialist roles / agent IDs / tools** — Codex implemented the worktree changes. Claude ran the local Ollama verification. Gemini via agy provided the readability method. Agent IDs and exact coding-agent versions are unknown.
- **Worker briefs** — Codex implemented the dashboard QA, fixed the two discovered defects, and produced reports and regression checks in the assigned worktree. Claude exercised the declared sample with the installed local model. Gemini supplied surface metrics for comparing the selection with the template.
- **Worker branches/worktrees and returned artifacts** — Codex used the assigned worktree. Claude supplied both Ollama JSON reports and relayed agy’s review output.
- **Parallel tasks / dependencies / unavailable capabilities** — The two Ollama runs bracketed the follow-up. Codex’s sandbox blocked transport socket binds. Claude completed the unrestricted suite.
- **Integrated revision and checks** — Candidate `dbc8d39` and the worktree follow-up have the check results recorded above.
- **Separate reviewer, revision and findings** — Gemini via agy accepted `dbc8d39` with suggestions and accepted the follow-up code diff with no findings.
- **Stop/retry decisions** — Used the dashboard environment after the bare interpreter failed to import Streamlit. Claude reran Ollama on the final harness.
