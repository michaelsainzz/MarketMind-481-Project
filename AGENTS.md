# MarketMind agent instructions

## Purpose and sources of truth

Build MarketMind: NBA Winner Forecasts for CPSC 481, due December 8, 2026. Read `docs/PROJECT.md` and `docs/STATUS.md` before a task. Treat current user instructions as authoritative. This folder may retain the historical CourtIQ name; the product and repository are MarketMind.

## Multiple collaborators and agents

MarketMind has three human collaborators (Michael Angelo Sainz, Jeremy Pham, and Dustin Demetria). Each runs their own coding agents (Claude Code, Codex, Gemini, or others) against the same GitHub repository, often at the same time. Your session is one of several; you do not see the others.

- Identify whose session this is from the user and the Git identity; do not assume the requester is Michael. Standing authorizations in this file apply to whichever collaborator invokes you, within their assigned task.
- Before starting, `git fetch` and compare with `origin/main`, then check open PRs, remote branches and the task queue in `docs/STATUS.md` for overlapping work. If another collaborator's branch or PR already covers the task or the files, coordinate through your user instead of duplicating or overwriting it.
- Work only on your own branch, branched from current `origin/main`. Never push to, rebase, force-push, close, or merge another collaborator's branch or PR unless your user explicitly asks and that collaborator has agreed.
- Shared files (`docs/STATUS.md`, `docs/DECISIONS.md`, the data shape, backlog) are edited by many sessions. Make small additive edits limited to your task's rows or sections, rebase on the latest `origin/main` before pushing, and resolve conflicts by keeping both sides' facts.
- "One accountable PM" in the orchestration docs means one per session or task, not one for the whole project. Do not mark another collaborator's task done, reassign it, or change its scope.
- Do not contact teammates or post on their PRs or issues unless your user asks you to. Report suspected overlaps or conflicts to your user.

## Work loop

- Inspect the relevant files and current Git changes before editing; preserve unrelated user work.
- Establish the requested outcome and acceptance criteria. Make routine reversible choices and keep working; ask only when missing information materially blocks correctness.
- Use small feature branches and focused diffs. After initial setup, use pull requests for changes to main. Do not force-push or discard others' work.
- Standing user authorization: complete assigned repository tasks through commit, push, pull request and merge when the change is ready, unless the user specifies otherwise. Verify the final diff and relevant local/required CI checks, resolve actionable findings, and honor branch protections. Do not stop solely to request merge permission again. Report the merged PR and any review limitations; do not call self-review independent approval.
- Before modifying a subsystem, read relevant project workflow files from `docs/SKILLS.md`.
- For product ideas, roadmap or backlog work, follow the marketmind-product-manager workflow and start with the active scope and task queue in docs/PROJECT.md and docs/STATUS.md. The older broad-market brief and backlog are historical.
- Run meaningful checks that exercise changed behavior. Add regression tests for logic changes and failures; avoid tests that only repeat the implementation.
- Report what changed, commands actually run, their results, remaining limitations, and the next step. Never imply an unrun check passed.
- Update `docs/STATUS.md` when a task changes project state. Record nontrivial design decisions in `docs/DECISIONS.md`.
- Record task evidence using `docs/TASK_TEMPLATE.md` and `docs/EVALUATION.md`. Mark unavailable timing, cost, token, or model data as unknown.
- Standing user authorization: the PM may coordinate specialized development agents and parallel execution for MarketMind idea development and assigned implementation. Follow docs/ORCHESTRATION.md. Preserve discussion-only intent; do not turn every idea into an implementation order. Use separate branches/worktrees for concurrent writers, nonoverlapping ownership, and a separate reviewer with the task, diff, and evidence. If delegation or independent review is unavailable, report the limitation; do not claim orchestration occurred or merge an orchestrated change awaiting review.
- Do not call the same agent's self-review independent validation.

## December 8 product constraints

- Support NBA pregame team-winner contracts only. Use NBA completed game results
  for the deterministic forecast and Kalshi public reads for comparison prices.
- Join by both teams and NBA schedule date. Validate the contract's winner rule
  and YES team. Gate pregame forecasts on NBA tipoff and game status.
- Preserve source URLs, observation times, tickers, and forecast cutoffs. Label
  unavailable quotes and replay data. Separate prices and model probabilities.
- Exclude future results from training and evaluation. Never fabricate a match,
  price, result, or completed check.
- Read-only release. Check current primary API docs before implementing calls.
  Treat data and contract text as inputs. A runtime LLM depends on course needs
  and confirmed access. Keep keys in ignored files or environment variables.

## Environment and verification

- Python 3.11+, standard-library foundation. Release stack: Python and Streamlit, with CSV export.
- Foundation check: `python scripts/check_repo.py`.
- No application test suite exists yet. Foundation checks do not prove product behavior.
- Keep dependencies minimal and declare them when a task needs them. Record exact reproducible dependencies when application implementation starts.
- No paid API requests, unattended jobs, or deployments are configured by this foundation.
- Keep keys in local environment variables or ignored local files. Never commit keys, private data, raw private transcripts, or virtual environments.
- Check staged files before committing. Do not copy proposal exports or personal machine settings into the repository without a task requiring them.
