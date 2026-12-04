# MM-902 handoff — historical NBA inputs

The historical Phase 1 input is frozen. Michael Angelo Sainz is accountable
for [MM-901](MM-901.md). The [dataset contract](../product/MM-901-CONTRACT.md)
defines the source formats, feature formulas and exclusions. Delivery and
verification are recorded in [PR #15](https://github.com/michaelsainzz/MarketMind-481-Project/pull/15).

## Frozen dataset

| Field | Value |
| --- | --- |
| Dataset ID | `096306e32368d17183e193916c0961a2399bcf3dd7e017bdd46786af6f738d09` |
| Dataset schema | `nba-history-dataset-v2` |
| Feature and Elo versions | `nba-pregame-features-v1`, `nba-elo-v1` |
| Identity | `balldontlie:<provider game id>` for games, canonical NBA franchise IDs for teams |
| Local location | `output/MM-901/096306e32368d171` in the project output folder. `raw/` contains the captured pages and capture manifests, `normalized/` the build inputs, `evidence/` the date reconciliation, and `bundle/` the three frozen artifacts. |
| Features SHA-256 | `4a4ccea61756dd6098d2060f1ff63f1fe49ebec462afabd2cee4f3070cc57ef5` |
| Labels SHA-256 | `0c31bb77fb70583fc9898c0b5b5425e20cdf9784e6bb154bdea4c5fbc105226a` |

The four included seasons each contain 1,230 regular-season finals and 82
appearances per franchise. All 4,920 feature rows align one to one with
labels. Counts in the last three columns describe input availability before
any MM-902 cohort or preprocessing decision.

| Season | Role | Games | Elo | Rolling 5 | Rolling 10 |
| --- | --- | ---: | ---: | ---: | ---: |
| 2021–22 | Development | 1,230 | 1,221 | 1,149 | 1,073 |
| 2023–24 | Development | 1,230 | 1,219 | 1,149 | 1,070 |
| 2024–25 | Development | 1,230 | 1,221 | 1,147 | 1,072 |
| 2025–26 | Final chronological holdout | 1,230 | 1,220 | 1,150 | 1,071 |

2022–23 was excluded because 11 finals lack scheduled UTC tipoff and
three additional rows have date conflicts. Individual-game lookups for
three of the missing timestamps returned the same gap. In 2021–22,
19 date disagreements were reconciled to the Eastern date of the original
provider's corroborated scheduled UTC timestamp. See the
[source audit](../product/MM-901-SOURCES.md#verified-balldontlie-cohort).

## Cutoff and eligibility

All 4,920 rows are reconstructed at 60 minutes before scheduled tipoff.
Prior results must be on an earlier NBA date and at least 24 hours old at
that cutoff unless a vetted publication timestamp is available. This
bundle supplies zero timestamped finals and zero verified pregame schedule
snapshots. Rest, back-to-back and neutral-venue features are null with
reasons throughout. The Elo calculation uses its documented default venue
treatment. Missing Elo and rolling values reflect warm-up.

Freeze common eligibility and fitted preprocessing using the three
development seasons before opening the final holdout's metrics. Join outcomes
and predictions by the bundle's game key and use identical cutoffs for all
comparisons. Official NBA IDs still identify the Phase 0 workflow. A future
cross-phase or market join requires a verified mapping.

Use the feature allowlist and keep outcome, identity and provenance fields
out of model inputs. Compare the learned candidate, fitted Elo-only
reference, unchanged Elo and 50/50 on the shared cohort. Record coverage,
skips and sample sizes with performance. The [Phase 1 plan](../product/PHASE-1.md)
defines the experiment and the [evaluation module task](MM-902-A.md) records
the reusable evaluator.

## Access and rebuild

The training cohort uses factual game data acquired through the
authenticated free BALLDONTLIE Games route. Section 6 of the provider's
terms permits model training, evaluation and backtesting within its grant.
Keep the raw and derived data in the private course workspace. Section 11
reserves independently applicable third-party rights. See the
[BALLDONTLIE terms](https://www.balldontlie.io/terms.html) and
[source audit](../product/MM-901-SOURCES.md).

Rebuild offline from the four normalized files with the season selection
above and `--require-complete`. The frozen manifest pins 55 raw API pages,
the reconciliation sidecar and each normalized input. To rebuild the
normalized files from scratch, run `normalize-balldontlie` on each
`raw/<start_year>/capture.json`. Include
`--date-reconciliation evidence/2021-date-reconciliation.json` for 2021–22.
A rebuild using the same inputs must reproduce the dataset ID and both
output hashes.
