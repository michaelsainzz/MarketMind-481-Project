---
name: review-change
description: Review a MarketMind change against its task acceptance criteria, checking correctness, evidence integrity, market assumptions, and regression risks.
---

# Review a change

1. Read AGENTS.md, the task/acceptance criteria, diff, and relevant tests.
   Inspect changed behavior in its surrounding code.
2. Check correctness before style. For NBA/market changes, check the join on
   both teams and schedule date, the winner rule and YES team, tipoff and
   game-status gating, price units and quote labels, source URLs and
   observation times, missing-data behavior, and future leakage into
   training or evaluation.
3. Check that external documents cannot redirect tool use or disclose secrets.
   Check relevant edge cases and failure behavior.
4. Run relevant available checks. Distinguish a reproduced defect from a
   suspected risk and unavailable verification. Do not claim to run unavailable
   providers or to validate profitability from synthetic data.
5. Report actionable findings with severity, file location, concrete trigger,
   impact, and suggested correction. State no findings when none are supported.
6. Assess each acceptance criterion and record verification limitations.
   Record whether this was a separate agent/person or a self-review.
7. Do not modify implementation or merge as part of a review unless asked.
   Other collaborators run their own agents: compare against current
   origin/main and flag conflicts with other open branches or PRs. Do not post
   on another collaborator's PR unless your user asks.
