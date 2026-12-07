# Measuring success

## Coding-agent experiment

Keep coding-agent performance separate from the product's paper-trading results.
Create one record per task/run from TASK_TEMPLATE.md. Record:
- Tool and exact model/version/settings when visible; otherwise unknown.
- Task and acceptance criteria declared before implementation.
- Starting commit, scope, and allowed tools.
- Start/end timestamps, elapsed time, and human review time when measured.
- Interventions: clarifications, redirected attempts, and human code corrections.
- Checks with command, exit status, and evidence.
- Independent review findings, rework cycles, regressions, and final outcome.
- API cost/token usage only when actually supplied by a provider or tool.
- Linked commit/PR and relevant artifacts, with secrets removed.

First-pass success = tasks accepted on the first submitted candidate without
corrective rework / completed tasks with an evaluated first candidate.
Report abandoned, blocked, and failed tasks separately to avoid survivorship bias.
Report the number of tasks and task complexity alongside any aggregate.

Do not call a cross-tool comparison controlled unless tasks, initial state,
acceptance criteria, permissions, and budgets are comparable. Record tool
limitations and learning effects. Do not infer productivity gains without a
measured comparison baseline. Avoid claiming agents wrote 100% of the project
unless the evidence supports that statement.

## December 8 course evaluation (Phase 0)

Verify the chronological Elo baseline, live matchup and dashboard, and CSV
observation and outcome path. Exercise missing or ambiguous quotes, stale
data, a game crossing tipoff, and upstream failure. Report the actual
observation window, counts and limitations. Label historical tests as
backtests and saved or synthetic cases as replay or test evidence. Keep
them outside prospective counts. A small sample can demonstrate the
collection path and report descriptive results.

[NBA-003](tasks/NBA-003.md) implements the observation and evaluation path in
[evaluation.py](../marketmind_dashboard/evaluation.py) and
[cli.py](../marketmind_dashboard/cli.py). Prospective rows need a scheduled
NBA game and NBA observation and record times strictly before tipoff. When
present, `collection_started_at` bounds observation times along with
`logged_at`. Legacy rows may omit collection start. An eligible market row
also requires both matched YES asks and a pregame quote observation within
the collection window. A model row requires both probabilities and a pregame
forecast cutoff at or before recording time. When forecast history provenance
is available, the history observation must be at or before the cutoff for
a live forecast. The cutoff may precede collection start. The offline Elo
backtest cites its later schedule capture and stays in replay mode. Only NBA finals with usable scores and matching game
identity resolve outcomes.

Each metric uses one eligible row per game. Market metrics take the latest
market row, model metrics take the latest forecast row, and the head-to-head
takes the latest row holding both. Report these denominators, data coverage,
unresolved games and ties. Higher YES ask defines the market favorite. Equal
asks and model probabilities of 50% count as ties and are excluded from the
corresponding favorite accuracy. Brier score uses the model probability or the
home YES ask divided by the sum of both asks. Retain the original prices
alongside this market proxy. In-game asks and scoreboard scores stay outside
pregame evaluation.

The optional NBA-003 [local ledger](../marketmind_dashboard/paper.py) uses
paired rows and simulates at most one YES contract per game at the observed
ask when the declared edge threshold is met. It reports gross settled results
and open trades. Fees, slippage and quoted size are outside that ledger. The
December 8 submission defers the portfolio and the 30-day experiment.

## Post-MVP product evaluation (Phases 1–7)

The [Phase 1 plan](product/PHASE-1.md) defines the first supervised
comparison and its promotion gate. Pair every evaluation game and cutoff
across unchanged Elo, the fitted Elo-only reference and the richer model.

Start designing the protocol with the richer NBA dataset and freeze it before
prospective collection. Version the eligible game and contract rules, decision
time and quote freshness, split dates, feature availability, model and prompt
versions, selection policies, metrics, and missing-data and skip rules. Keep
source references, publication and retrieval times, decisions, outcomes, and
reasons for exclusions. For backtests, use chronological training, validation
and held-out windows or walk-forward testing. At each decision use information
demonstrably available then. Reserve future injury, lineup, result and quote
updates for later time windows. Report fixtures, backtests and prospective
observations as distinct cohorts.

Compare NBA-only Elo, advanced NBA-only forecasting, a quote-only market
benchmark, and a separately labeled market-informed model. Score the variants
on the same eligible resolved games and decision times. Report standalone
coverage and exclusions alongside matched results. Record the conversion from
quotes to the market probability proxy and retain executable prices separately.
Report winner accuracy, Brier score, log loss and calibration with sample sizes
and uncertainty. Explain ties, missing data and sparse calibration bins.

Evaluate the runtime research agent by pairing runs with and without tool-based
research on the same games, cutoffs, base forecasts and decision policy. Record
whether research changed evidence, estimates, rankings or skips. Review a
declared sample for citation support, factual accuracy, source freshness,
contradictions and usefulness. Include tool failures, unsupported claims,
abstentions, latency and known usage costs. Evaluate market-wide coverage and
skips on the full eligible slate.

Evaluate paper allocation with the same eligible opportunities, timestamps,
starting capital and cost assumptions across policies, including a cash-only
reference and a declared market-based policy. Freeze position and correlated
exposure limits, quote freshness and depth, fees, slippage, fill rules and
settlement treatment. Include partial fills and skips, capital tied up,
concentration, worst loss, drawdown, gross and net P&L, and unresolved exposure.
Track research costs separately and show the combined result if costs are
known. Use deterministic calculations, stress test worse fills and adverse
outcomes, and keep all execution simulated.

The [November proposal](product/BRIEF.md) preserves its 30-day design and
historical target. A prospective 30-day report requires 30 elapsed days after
the protocol and end-to-end collection workflow are ready. Report actual
interim windows and coverage and publish negative and inconclusive results.

Experimental forecast (MM-908). Observation rows may carry the MM-902
experimental forecast in separate `experimental_*` columns (model version,
freeze ID, cutoff, probabilities, missing inputs), held to Elo's pregame
rules. `evaluate` reports Elo versus experimental on the latest row holding
both forecasts per game, with sample size, favorite wins, ties and Brier
score, separately from market coverage. It is not a promotion test: that
remains MM-902's frozen holdout protocol. See [MM-908](tasks/MM-908.md).

## Verification boundary

`python scripts/check_repo.py` verifies repository structure, instruction
imports, workflow-copy consistency and Python syntax. Application tests and
recorded live/replay checks provide separate product evidence. See
[STATUS.md](STATUS.md) and the linked task records for revision-specific results.

## Phase 1.5 recap evaluation (planned)

See [Phase 1.5](product/PHASE-1-5.md). Evaluate factual grounding, cutoff integrity, fallback and cache behavior separately from forecast skill. Declare a small pregame/final/replay/failure sample, count supported and unsupported claims against evidence IDs, require zero unsupported accepted factual claims, and report missing-data abstentions, latency, cache hits and exact local model version or unknown. Compare template and LLM readability; do not claim prediction improvement. Save redacted reproducible examples, tests, limitations and independent review in MM-AI-001 through MM-AI-005.
