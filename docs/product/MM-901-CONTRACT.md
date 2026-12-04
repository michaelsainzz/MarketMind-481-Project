# MM-901 pregame dataset contract

This is the input/output contract for MM-902. The
[source audit](MM-901-SOURCES.md) verifies technical coverage of five recent
NBA seasons in Bill Mill's archive and records the selected free
BALLDONTLIE route. The checked-in synthetic
example exercises the contract and is excluded from model evaluation.
It yields the [12-game synthetic bundle](../examples/mm-901-synthetic-dataset/manifest.json).

## Rebuild the example

From the repository root with Python 3.11 or later:

```sh
mkdir -p output
python -m marketmind_dashboard.historical build \
  --input docs/examples/mm-901-synthetic-history.json \
  --input docs/examples/mm-901-synthetic-schedule.json \
  --output output/mm-901-synthetic
```

Choose a fresh output directory for each rebuild. The bundles are immutable
and contain SHA-256 hashes. Rebuilding from identical input bytes and selected
seasons produces identical files. The historical CLI uses the standard library
and works offline. Keep raw acquisitions and private bundles in ignored paths.

For an authorized saved NBA schedule, the existing Phase 0 capture format
can be converted without live calls. The converted file retains its capture
time and contains final results. It supplies no pregame schedule history.

```sh
python -m marketmind_dashboard.historical normalize-nba \
  --input data/raw/nba-schedule-saved.json \
  --output output/normalized-history.json
```

Pass one or more `--input` paths to `build`. For the planned training
handoff, select the intended seasons explicitly with repeated `--season`
arguments and use `--require-complete`. It requires at least two complete
seasons, every selected team at its expected game count and clean finals.
Duplicate and conflicting records have separate diagnostics. A team appearing
in two different games at the same UTC tipoff is a conflict. This gate checks
data coverage. Source rights and feature availability
require the separate evidence in the task record and manifest.

## Capture an approved BALLDONTLIE cohort

Use a BALLDONTLIE key from the free NBA plan. Store it in an ignored private
file or the `BALLDONTLIE_API_KEY` environment variable. The acquisition
script respects the free-tier rate and saves the original pages along with
their request URLs and UTC capture times. The key stays in the request
header. Run one capture at a time for the same key.

```sh
python scripts/fetch_balldontlie_games.py \
  --season 2024 --season 2025 \
  --output data/private/mm901/bdl-minimum \
  --key-file data/private/balldontlie-api-key

python -m marketmind_dashboard.historical normalize-balldontlie \
  --capture data/private/mm901/bdl-minimum/2024/capture.json \
  --output data/private/mm901/2024-normalized.json
python -m marketmind_dashboard.historical normalize-balldontlie \
  --capture data/private/mm901/bdl-minimum/2025/capture.json \
  --output data/private/mm901/2025-normalized.json

python -m marketmind_dashboard.historical build \
  --input data/private/mm901/2024-normalized.json \
  --input data/private/mm901/2025-normalized.json \
  --season 2024-25 --season 2025-26 \
  --require-complete --output data/private/mm901/bundle
```

Select `--season 2021`, `--season 2022` and `--season 2023` for the
earlier seasons when available. The capture format
`balldontlie-games-capture-v2` records the full cursor walks for
`regular` and, beginning in 2023–24, `ist`. The normalizer reconciles
matching rows by provider game ID, removes the non-regular-season Cup
championship and reports raw hashes and exclusions. A regular-season Cup
game remains eligible. The normalizer validates the capture pages, counts
and source dates. Late-captured rows support historical reconstruction.
Actual pregame schedule evidence is needed for rest and target venue.

The date validator requires the provider date and the authenticated UTC
timestamp's Eastern day to agree. For a separately corroborated disagreement,
pass `--date-reconciliation PATH` to the normalizer. The
`balldontlie-date-reconciliation-v1` sidecar names the season, evidence source
and actual review time, and precisely matches each provider ID, original date
and UTC timestamp. The normalizer computes the Eastern day from the captured
timestamp and records the original date and evidence with the source.
Reconciliation cannot supply a missing tipoff or turn a reconstruction into
a contemporaneous forecast. Keep its file with the frozen raw inputs.

The BALLDONTLIE input is `nba-history-input-v2` with
`game_id_namespace=balldontlie` and game IDs like
`balldontlie:12345`. Team IDs still use the canonical NBA franchise
mapping. The output manifest is `nba-history-dataset-v2`. Provider and
official game-ID inputs belong in separate builds. Phase 0 uses the
official NBA identity and live workflow. The v2 bundle uses the same Elo
rating rules and `nba-pregame-features-v1` formulas as v1. A later cross-phase
evaluation needs verified one-to-one mapping evidence.

## Normalized v1 inputs

Each `nba-history-input-v1` JSON input has the following fields.

| Field | Meaning |
| --- | --- |
| `schema_version` | Fixed string `nba-history-input-v1`. |
| `source.url`, `source.observed_at` | Source reference and actual UTC capture time. Retain the original input files separately. |
| `synthetic` | Optional boolean. Set true for generated inputs. Synthetic and historical inputs cannot be mixed. |
| `games` | Validated regular-season finals from one capture. An archival schedule-only capture can supply an empty array. |
| `schedule` | Optional separately captured historical schedule evidence described below. |

Each final has an NBA `002` game ID with its leading zeros, `schedule_date`
in NBA Eastern date, an aware `tipoff_utc`, integer `home_team_id` and
`away_team_id`, and distinct positive integer `home_score` and
`away_score`. Use the designated sides at neutral venues. `is_neutral` is
a source boolean or null. Keep venue discrepancies in the source audit and
use null when the flag cannot be reconciled. Supply `result_available_at`
and `result_evidence_url` together only when the URL supports the recorded
first availability of that final. It must follow tipoff and be at or before
the result's capture. Keep a later archive observation as a later observation.

An input schedule snapshot uses a `schedule` object containing `season` (`YYYY-YY`), `complete_through`
(NBA date through which the captured schedule is attested complete, at or
before the observation's NBA date) and `games` with the same identity, date, tipoff and optional neutral flag,
without scores. Its enclosing source observation must independently reflect
when this schedule was captured. Keep distinct independently observed
schedule and result files when their times differ.

## Cutoff and feature rules

- Every vector has a historical issuance cutoff 60 minutes before the
  target's scheduled tipoff. The latest nonconflicting applicable schedule
  observed by that cutoff can corroborate the target's game identity and
  tipoff. A contradictory revision, conflicting equally recent snapshots or
  missing matchup in a schedule attested complete through the target date
  excludes the target. A partial or unavailable schedule permits a
  reconstructed cutoff.
  Historical reconstructions never count as prospectively issued forecasts.
- A result must be from a prior tipoff in the same season. A verified
  availability time must be at or before cutoff. With no such evidence,
  require an earlier NBA date and at least 24 hours since scheduled tipoff.
  Report how many results used each rule. Exclude a known late final even if
  it would pass the reconstruction rule.
- `win_rate_diff_5` and `win_rate_diff_10` are the target home team's
  trailing fraction of wins minus the target away team's. `point_diff_diff_5`
  and `point_diff_diff_10` use the mean of each team's scored minus allowed
  points over its own window, then subtract away from home. Order eligible
  games by UTC tipoff, then game ID. At the start of each season, or any time
  either team lacks a full window, emit null with `insufficient_history`.
- `elo_home_win_probability` and `elo_away_win_probability` use existing
  `nba-elo-v1` with its earlier-date/24-hour replay rule and exclude any
  known late final. Past result venue flags are treated as reconstructed inputs and retained in
  the labels for reproducibility. Elo starts each season at the existing rating and uses
  the existing home-advantage rule for unknown venue. `elo_home_log_odds`
  is computed as the natural logarithm of clipped home probability divided by
  one minus that clipped value. The clipping interval is
  `[0.000001, 0.999999]`. All three values are null when no Elo final qualifies.
- `home_rest_days` and `away_rest_days` are NBA calendar off-days since
  each team's prior scheduled game, with zero corresponding to its
  `*_back_to_back` indicator. Compute these from verified schedule coverage
  available at cutoff. `venue_is_neutral` is the archived pregame flag.
  Emit nulls with reasons where the schedule evidence does not
  substantiate a value. Rest uses the archived schedule at issuance, so
  outcome backfills and later revisions do not change it.

## Artifacts and MM-902 handoff

| Artifact | Contents |
| --- | --- |
| `manifest.json` | Dataset schema `nba-history-dataset-v1` or `nba-history-dataset-v2`, feature version `nba-pregame-features-v1`, Elo version, frozen rules, source capture times and digests, coverage by season/team, issues, skipped targets, missing counts and file digests. `dataset_id` hashes the canonical compact manifest without its own ID. |
| `features.jsonl` | Game key, season, NBA date, tipoff, cutoff and basis, sides, input provenance, history references, and the nested `features` and `missing` maps. |
| `labels.jsonl` | NBA game key and identity, eventual home and away scores, binary `home_win`, and final result evidence for every usable final, including games whose own feature target was skipped. |

MM-902 uses only the keys and values allowed by the feature contract as model
inputs. Keep labels and provenance out of feature selection. Join outcomes from
features to labels by the bundle's game ID for scoring and drop labels without aligned
vectors from the evaluation cohort. Compare models on identical games and cutoffs.
Set chronological training and validation windows before opening the final
complete-season holdout. Report exclusions and feature coverage with cohort
size. Use the synthetic example or an exploratory archive only for development.
