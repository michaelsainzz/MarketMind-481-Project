# Decisions

## December 1, 2026 — NBA-only December 8 release

The team narrowed the course release to NBA and Kalshi. Ship pregame NBA
winner forecasts from an Elo baseline using NBA results, with Kalshi team-winner
prices for comparison and one Streamlit page. Use a saved replay to make
the demonstration reproducible. Defer broad browsing, props, scheduled picks,
the portfolio and the prospective 30-day experiment. Preserve the historical
November plan as context. Add a runtime explanation only if required for the
course and feasible with confirmed access. See [scope](PROJECT.md) and
[verified feeds](tasks/NBA-001.md).

## December 1, 2026 — NBA first and agentic decision support after the MVP

Michael confirmed the broader product direction from the *Define Project
Goals* discussion. December 8 remains Phase 0 and keeps the current NBA-only,
read-only course scope. NBA-003 retains the live, logging and evaluation slice
merged in PR #9, including its optional local ledger. NBA-006 retains the Elo
and forecast export slice. NBA-005 owns the combined release checks and review.
The release defers the portfolio and 30-day experiment.

After the MVP, sequence richer as-of NBA evidence, advanced NBA-only
forecasting, a separately benchmarked market-informed forecast, bounded
runtime tool-calling research, market-wide analysis, paper risk and allocation,
and system evaluation. Elo remains an NBA-only baseline. Compare performance
on matched outcomes and times against a market-only benchmark and measure
the research agent's incremental contribution. The plan treats improved
prediction and decision quality as hypotheses. Preserve the November proposal
and its story IDs. Broader category support stays a future ambition.

Provider and approved source access, data coverage, paper-risk settings and the
prospective collection window remain open for their dependent tasks. Suggested
owners are pending team agreement. This planning change authorizes no feature
implementation, paid requests, or order execution.

## December 1, 2026 — Version the Phase 0 Elo baseline

Use same-season NBA regular-season finals, a 1500 starting rating, a
fixed update factor of 20 and a 65-point home adjustment when the feed
does not mark a neutral venue. Use win/loss updates without margin, reset
each season, and keep Kalshi prices outside the model. Live forecasts
require a history snapshot observed by their cutoff. For the December 1
replay, keep the actual capture time of the later NBA schedule and label the
reconstruction a backtest. Require an earlier NBA date and a tipoff at
least 24 hours before the historical cutoff for each replay result.
See [NBA-006](tasks/NBA-006.md).

## December 1, 2026 — Plan the first learned NBA win forecast

Phase 1 pairs the historical NBA data audit with a supervised forecasting
pilot. A regularized logistic regression on pregame team statistics is the
recommended first candidate. Compare with unchanged Elo and a fitted
Elo-only reference so the evaluation can measure what the added features
contribute. Phase 2 remains the expansion stage for richer inputs and models.

Keep the existing dashboard baseline labeled **Elo Win Forecast** in the
planned presentation. Show a qualified pilot separately and preserve its
version, cutoff and provenance. Market asks stay separate. The
[Phase 1 plan](product/PHASE-1.md) records the data evidence, candidate
requirements and performance gate. The December 8 release remains Phase 0.

## Bootstrap: shared instructions and repository workflows

Keep shared rules in AGENTS.md. Use CLAUDE.md and GEMINI.md imports.
Keep canonical SKILL.md workflows in .agents/skills and generate ordinary copies
for Claude discovery. Avoid manually maintained duplicate instructions.

Use Python 3.11+ and standard-library checks at bootstrap. Introduce application
dependencies, provider adapters, and a reproducible dependency lock when they
are needed by implementation tasks.

Keep coding-agent evaluation separate from product evaluation. Use recorded
evidence and explicit unknowns; start with a single accountable implementation
agent per task and a distinct review pass.

Runtime provider/model/search choice, API access, and experiment position limits
remain undecided. Do not silently treat these as configured.

## November 5, 2026 — Reusable product manager and proposed backlog

Implement the requested product manager role as a repository-local skill in
the existing shared workflow system, with context in docs/product/BRIEF.md and
stable epic/story IDs in docs/product/BACKLOG.md. This is invocable planning
guidance, not an additional runtime LLM service or unattended worker. Generate
the Claude copy through the existing sync script. Use explicit file loading
where native discovery is unverified.

Keep accepted product scope separate from proposed delivery decomposition.
Do not revive historical NBA-only, weather-first or named-provider proposals.
Preserve the agreed offline first milestone as MM-101. Recommend a bounded
single research workflow initially; multi-agent runtime architecture is an
optional idea, not a settled requirement.

The full prospective evaluation requires 30 days after collection readiness.
No delivery dates, accepted story assignments, paid-call budgets, or experiment
parameters are set by this planning change. Resolve those decisions before
dependent execution, without blocking unrelated offline work.

## Standing authorization — finish repository tasks through merge

User clarified that assigned tasks include merging ready changes unless otherwise
specified. Commit and push focused changes, open a PR, verify the final diff and
relevant local/required CI checks, resolve findings, and merge under that standing
authorization. Respect branch protections and explicit task exceptions. Preserve
honest review evidence; this authorization does not turn self-review into an
independent review or authorize unrelated actions.

## November 6, 2026 — PM-led development orchestration

Michael requested specialized roles, parallel execution and cross-checking so
he can direct the project through ideas. Authorize the PM to coordinate
specialized development agents within invoked project sessions. Preserve
exploration-only intent; build requests permit bounded delivery through the
existing PR/merge workflow. Use dependency-aware work splits, isolated concurrent
writers, a separate reviewer and verification of the combined result.

Keep one accountable PM and one owner per task. Use roles as needed rather than
launching a fixed large team. If review or delegation tools are unavailable,
report that honestly and leave orchestrated merges review-pending. No provider
diversity, product success, speedup or autonomous background service is implied.
The bounded product research workflow and external-action/spending constraints
remain unchanged. Operational details are in ORCHESTRATION.md.

## December 1, 2026 — NBA-003 redefined; Elo moves to NBA-006

Dustin redefined NBA-003 as market-data integration, evaluation and paper
trading. The Elo model and forecast export keep their scope under the new ID
NBA-006, still suggested for Michael; Michael's confirmation is pending.
Paper trading, previously deferred, enters the release only as a simulated
ledger over logged pregame observations: one YES contract at the observed ask
when the model edge meets a declared threshold, settled on the NBA final.
No orders, keys or account access exist; fees, slippage and ask size are not
modeled, and a short sample makes no profitability claim. Evaluation uses the
latest matched observation before tipoff per game, excludes replay rows from
prospective counts, and treats equal YES asks as a market-favorite tie.

## December 1, 2026 — NBA-003 review fixes and in-game prices

Michael's review issues #5–#8 change three NBA-003 rules. Evaluation now
selects the latest eligible row per game separately for market, model and
head-to-head metrics, replacing the single latest matched row above. A live row
is pregame evidence only when the NBA status was scheduled and the NBA, Kalshi
and forecast timestamps are present, ordered and before tipoff; the recorded
time (`logged_at`, taken after the reads) must also precede tipoff. The live
dashboard re-checks tipoff on every render, so cached pregame data stops being
shown as a pregame comparison once the game starts. Separately, Dustin asked
for live mode to show validated in-game Kalshi YES asks after tipoff; these
are labeled as in-game, show only when read after tipoff, and never enter the
observation log or evaluation.

## December 1, 2026 — Live scores alongside in-game prices

Michael confirmed that Live today should keep in-game Kalshi asks and show
updating NBA scores. The live panel refreshes about every 15 seconds while
open. An NBA in-progress or final status ends the live pregame forecast even
if the scheduled tipoff is in the future. In-game quotes must be captured at
or after scheduled tipoff or after an NBA observation that confirms the game
has started. The display labels which evidence applies. In-progress scores
stay in the scoreboard display records. Forecast and evaluation inputs
continue to use final NBA scores only.

## December 3, 2026 — Freeze the MM-901 historical reconstruction contract

Michael is the accountable owner of MM-901. Target 2021–22 through
2025–26, preserving the two-complete-season minimum and a chronological
holdout for MM-902. Technical coverage, evidence at cutoff and permitted
use each need their own verification.

For the offline dataset, issue reconstructed cutoffs at 60 minutes before
scheduled tipoff. Use the earlier-NBA-date and 24-hour result buffer when
no earlier result-publication evidence exists. Keep documented availability
for late results. Use captured pregame schedule evidence for rest and the
target venue, with explicit missing values and reasons. Preserve the Phase 0
Elo model ID and behavior. Separate feature rows from outcomes and pin input
and output bytes. See the [source audit](product/MM-901-SOURCES.md) and
[feature contract](product/MM-901-CONTRACT.md).

Release the initial code and synthetic contract evidence through ordinary
review. The full historical handoff remains pending source-use clearance.
The feature work neither trains a model nor integrates the dashboard pilot.

## December 3, 2026 — Use BALLDONTLIE identifiers for offline Phase 1

Michael approved the BALLDONTLIE Games route under the published free API
terms and stable provider game IDs for the isolated Phase 1 cohort.
Use the same namespaced keys for feature rows, outcomes and Elo comparisons.
Continue using official NBA IDs in the Phase 0 workflow. Require a
verified mapping before joining forecasts or outcomes across
these namespaces. The training cohort remains subject to the verified
complete-season and cutoff acceptance criteria in [MM-901](tasks/MM-901.md).

## December 3, 2026 — MM-902-B: keep the model, revise calibration measurement

Retain the frozen full model as experimental. Neither the prespecified
season-phase test nor the exploratory development comparisons justify a
new model version. The 2025–26 holdout missed the published calibration
gate. The reanalysis reproduces that result and describes its uncertainty.
It does not establish which effects explain the binned ECE gap.

The `mm-902-b-calibration-v2` protocol retains the MM-902 skill gates and
shared eligible cohort. It screens global logit-linear calibration using
point-estimate bands for the intercept [−0.20, 0.20] and slope [0.75, 1.33].
A pass cannot certify local calibration or justify promotion. ECE and its
intervals are descriptive in v2. The 0.8% false-fail simulation result
assumes fixed predictions from one development fold and independent
Bernoulli outcomes under a calibrated logit-linear map.

V2 was written after the post-hoc v1 result was known. The full 2026–27
regular season is the first independent test of v2, evaluated once
after it ends using the frozen model. Phase 2 can investigate season drift,
early-season Elo carry-over and local calibration on larger independent
samples. See [MM-902-B](tasks/MM-902-B.md).

## December 4, 2026 — MM-908 serves the MM-902 model as an experimental pilot

Dustin asked to design and integrate MM-908 now; the team treats task
ownership as shared. The dashboard shows `nba-logistic-full-v1` in its own
**Statistical Win Forecast (Experimental)** panel below **Elo Win Forecast**,
with the holdout caveat, because MM-902 missed its calibration gate. The
fitted artifact stays private: the app reads `frozen.json` from
`MARKETMIND_MM902_FROZEN`, re-checks MM-902's hash and protocol, and accepts
only the reviewed freeze `58b2c748765ce3b8…`. Without it the panel gives a
reason and Elo is unaffected.

The experimental forecast exists only where Elo qualifies and uses Elo's
cutoff, schedule snapshot and eligible finals, recomputing the MM-901
team-level formulas from official NBA scores. This applies the model's
coefficients without joining forecasts or outcomes across the BALLDONTLIE
and NBA ID namespaces. The serving history differs from the 24-hour
reconstruction used in training, so live calibration is unmeasured. Logs gain
separate `experimental_*` columns, and Elo-versus-experimental results are
reported apart from market coverage. See [MM-908](tasks/MM-908.md).

## December 4, 2026 — MM-909 dashboard theme and matchup header

Michael asked for a significantly better-looking dashboard. The redesign is
presentation only: data, gates, comparisons and exports are unchanged. A
committed `.streamlit/config.toml` sets a light chalk and dark navy theme with
Big Shoulders Display headings and Atkinson Hyperlegible Next body text. Each
series keeps one color: Elo steel blue, experimental teal (dashed or hollow),
Kalshi prices maple. A new matchup header plots only model probabilities on one
away-to-home scale, so prices are never drawn as probabilities, and it receives
no forecast once the pregame gate closes. Review and merge of this side project
were delegated to Antigravity. See [MM-909](tasks/MM-909.md).

## December 4, 2026 — Ship the reviewed MM-902 coefficients so anyone can run the full demo

Michael will submit the project to the course professor, who must run the
complete dashboard from the repository. This supersedes the MM-908 decision to
keep the fitted artifact private. The reviewed freeze `58b2c748765ce3b8…` is
committed as `marketmind_dashboard/models/mm902-58b2c748765ce3b8-frozen.json`
(about 6 KB). It holds only the fitted coefficients, feature means and scales,
the protocol specification, per-season eligible game counts and dataset and
freeze hashes: no game rows, team histories or forecasts. The app loads it by
default, still re-checks the hash and protocol and accepts only the reviewed
freeze; `MARKETMIND_MM902_FROZEN` can name another copy. Row-level holdout
forecasts, holdout results and the MM-901 data bundle stay private in
`output/`.

HTTPS reads now verify certificates against the `certifi` bundle (declared in
`requirements-dashboard.txt`) unless `SSL_CERT_FILE` or `SSL_CERT_DIR` is set,
because the python.org macOS Python has no usable system trust store and Live
today failed there with `CERTIFICATE_VERIFY_FAILED`. Verification stays on.

## December 5, 2026 — Phase 1 complete; carry-over becomes Pre-Phase 2

Michael marked Phase 1 complete. It answered its question: on the
2025–26 holdout the learned model beat unchanged and fitted Elo on Brier
score, with intervals below zero, but missed the calibration safeguard,
so it stays experimental. The plan allows that outcome and requires
publishing it.

The unfinished evidence stays attached to Phase 1 rather than being
dropped. It moves to a Pre-Phase 2 stage before Phase 2: the prospective
record (MM-910), the v2 calibration confirmation on the full 2026–27
season, and schedule-history inputs (MM-911, proposed). Pre-Phase 2 is
deferred until after the December 10 presentation; MM-910's scoring
additions are not built. See [Pre-Phase 2](product/PRE-PHASE-2.md).

## December 7, 2026 — Bounded Phase 1.5 game recap generator

Michael Sainz approved the [Phase 1.5 plan](product/PHASE-1-5.md) and owns MM-AI-001 through MM-AI-005. Use available Elo and experimental logistic forecasts, immutable as-of inputs, separate validated YES asks and verified NBA finals. Prefer local Ollama Qwen 3.5 9B, subject to exact tag/access and hardware verification; no cloud or automatic download. Deterministic evidence, calculations, validation and fallback protect against unsupported claims and hindsight. This is an explanation layer, not model promotion, research, trading or a change to Phase 0/Pre-Phase 2. Planning only; no feature implementation or presentation work.

## December 7, 2026 — MM-AI-001 local model client boundaries

Ollama runs from the Homebrew `ollama` formula with no login service or auto-updating app; the developer starts `ollama serve` and pulls models explicitly. `marketmind_dashboard/local_llm.py` uses only the standard library: `http.client` to a pinned loopback address (no redirects, no proxies), one non-streaming `/api/chat` call with a JSON schema, `think: false`, temperature 0, a fixed seed, a token budget, an overall deadline and a 1 MiB response cap. It is off unless `MARKETMIND_LLM_ENABLED` is true and returns typed failures instead of raising. A configured fallback tag is tried only when the server reports the primary tag as not installed, so one action never spends two inferences. Schema, factual and evidence validation stay in MM-AI-003. See [MM-AI-001](tasks/MM-AI-001.md).

## December 7, 2026 — MM-AI-002 evidence envelope and snapshot store

The recap generator's evidence is one immutable JSON envelope per game and mode (`mm-ai-002.game-context.v1`), named by the SHA-256 of its canonical bytes and saved under the ignored `data/private/game-context/`. It whitelists every field, uses stable evidence IDs and closed reason codes, takes team names from a tricode table and keeps only the exact NBA and Kalshi public endpoints, so no scores, in-game status, contract text or provider prose can reach a prompt. Quote eligibility reuses MM-908-A's `compare`; each ask must be this game's own contract. Experimental contributions are signed home log-odds on the reviewed freeze's transform, kept only when they reproduce the served probability, and re-verified against the freeze on read; Elo has no breakdown because its ratings are not captured. Loading recomputes the evidence rather than trusting it, and a final is re-derived from its saved snapshot. Observation-log rows give limited summaries whose asks are never compared. The CSV log format is unchanged. See [MM-AI-002](tasks/MM-AI-002.md).

## December 7, 2026 — MM-AI-003 the model selects, Python states

Insight text is grounded by construction rather than checked after the fact. `marketmind_dashboard/insights.py` builds a catalog of typed claims from one validated MM-AI-002 snapshot (and, for a recap, the final derived from that exact snapshot); each claim carries evidence IDs and exact values, and Python writes its sentence. Python always shows a core (pregame: each forecast, the model comparison, the largest verified contribution and each model's comparison with its favorite's ask; postgame: the result, each saved pick and the probability it gave the winner), so coverage never depends on the model. The local model adds and orders up to four optional catalog claims, and an answer is accepted only if every claim is identical to one. Free model prose was rejected for v1 because it cannot be verified for invented facts or for which team a number belongs to, and the phase requires zero unsupported claims. Notices (provenance, experimental status, not causal, not advice, missing evidence, no outcome explanation) never depend on the model; every failure renders all catalog claims deterministically with a reason; one Generate is one request. See [MM-AI-003](tasks/MM-AI-003.md).

## December 7, 2026 — MM-AI-004 the dashboard reads; only a click infers

The dashboard shows insights from a local cache and runs the local model only in an explicit Generate, Retry or Generate recap callback, never on render or the 15-second live refresh, and never in the background. Generate saves the pregame evidence first, and the live save rechecks tipoff and status, so a too-late click saves and sends nothing; an answer that lands after tipoff is labeled historical. Cache entries are keyed by MM-AI-003's `cache_key` with the model's `tag@digest` from `/api/tags` (rechecked at most once a minute), so a new model, prompt, schema, catalog, result or snapshot is a miss; fallbacks are cached separately and an LLM answer is preferred when the same model is installed. Each read re-validates the entry against today's catalog, so a tampered or stale file is a miss rather than shown text. A background job or automatic generation was rejected: the phase forbids inference on refresh, and a click keeps cost and timing visible to the user. See [MM-AI-004](tasks/MM-AI-004.md).

## December 7, 2026 — MM-AI-005 verifies rendered insights from source fields

The QA checker independently recomputes claim values from saved source rows and checks the full rendered text. Intentional wording changes require updating both paths. The readability comparison measures the selection of fixed statements against the full template. The published evidence separates the scripted run and the final local Ollama run. See [MM-AI-005](tasks/MM-AI-005.md).
