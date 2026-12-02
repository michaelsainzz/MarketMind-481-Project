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

## December 8 evaluation

Record pregame predictions and market observations with their cutoffs and source
timestamps. For each resolved game, report whether the forecast favorite won.
Report sample size and missing observations. Use the same games and comparable
observation times for a head-to-head market-favorite comparison, with a declared
price basis and ties policy. Label chronological historical tests as backtests
and require pregame timestamps for claims of prospective performance. Keep
synthetic fixtures and demo replays out of prospective result counts unless
they reproduce an independently logged prospective observation.

The December 8 release defers the paper portfolio and the proposed November
30-day experiment. The NBA-003 branch includes an optional local simulation
over logged pregame observations. It uses one YES contract at the observed ask
when the model edge meets a declared threshold, settling on the NBA final.
Fees, slippage and ask size are outside the simulation. A short NBA sample
cannot establish profitability or superiority over the market.

Implementation: `marketmind_dashboard/evaluation.py` (log, outcomes, metrics),
`paper.py` (ledger) and `cli.py`. The market favorite is the higher YES ask;
equal asks are ties, excluded and counted. The market Brier score normalizes
the two asks to sum to one.

Pregame proof. Each log row carries `collection_started_at` (snapshot run
start), `nba_observed_at` and `market_observed_at` (when each public response
arrived) and `logged_at` (recorded after the reads). A live row qualifies only
if the NBA status was scheduled, the required timestamps are present and
ordered (start ≤ observations ≤ `logged_at`), and every one is strictly before
tipoff. `logged_at < tipoff` proves the observation and any forecast existed
before the game. Replay rows are recorded later, so only their observation
timestamps are checked, and they stay out of prospective metrics by default.

Sample selection. Each metric uses its own latest eligible row per game:
market metrics the latest pregame market row, model metrics the latest pregame
forecast row (with or without Kalshi coverage), and the head-to-head the latest
row holding both. A later one-sided row never erases an earlier pair. Each game
counts once per metric, and the summary reports each metric's sample size. The
paper ledger trades only on the paired sample.

## Bootstrap verification boundary

The repository check verifies instruction imports, workflow-copy consistency,
required files, and Python syntax. It does not test any market integration,
research quality, profitability, or installed coding tool. There is no product
test suite or completed product experiment at bootstrap.
