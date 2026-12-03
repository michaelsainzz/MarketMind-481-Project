# MM-901 historical NBA source audit

The audit ran on December 3, 2026. The five source years below refer to the NBA
season ending in that year. Technical coverage and fitness for the proposed use
are assessed independently.

| Source | Observed access, coverage and limitations | Usage evidence |
| --- | --- | --- |
| [Bill Mill's NBA data](https://github.com/llimllib/nba_data) | Read the five season files for each of `schedule` and `team_game_logs`. The designated home and away teams and UTC scheduled tipoff come from `schedule`; scores come from the two team logs. `games` alone loses the designated sides at neutral sites. Historical schedule files were first captured in November 2026, and the archive does not establish historical result-publication times. | Public Parquet access verified. GitHub repository metadata reports no license. The NBA statistics tables derive from NBA Stats. The repository and its data dictionary supply no verified grant for this project. |
| [`nba_api` NBA Stats integration](https://github.com/swar/nba_api/tree/master/docs/nba_api/stats) | `LeagueGameLog` exposes team results, IDs and game dates by season. It needs a separate UTC tipoff/venue source. Endpoint reliability varies by network and the available docs do not promise historical schedule revisions, final-publication times or a service level. Phase 0 previously observed errors on the ordinary NBA stats/CDN hosts. | The [client README](https://github.com/swar/nba_api#license) points to NBA terms for retrieved data. Client code permissions apply separately. |
| [Eoin Moore on Kaggle](https://www.kaggle.com/datasets/eoinamoore/historical-nba-data-and-player-box-scores) | Metadata accessible for v565, last updated Dec 3, 2026, about 1.88 GB. Game and player data are plausible secondary checks. Full file coverage was not tested; the publisher reports intermittent refresh/full ZIP problems. | Listed CC0 by the uploader. NBA-derived inputs and the intended usage still require verification. |
| [Wyatt Walsh on Kaggle](https://www.kaggle.com/datasets/wyattowalsh/basketball) | Metadata accessible for v238, last updated June 29, 2026, about 4.66 GB. NBA Stats database and box/play-by-play tables. Full file coverage, timestamp joins and historical revisions were not tested. | Listed CC BY-SA 4.0 by the uploader. Verify upstream rights and attribution/share-alike obligations before relying on it. |
| [Nathan Lauga on Kaggle](https://www.kaggle.com/datasets/nathanlauga/nba-games) | Metadata accessible for v10, last updated Dec 23, 2022, about 113 MB. Stale for the five recent seasons; game dates alone cannot support historical UTC cutoffs. | Metadata license is Unknown. |
| [MarketMind's NBA schedule and scoreboard](../tasks/NBA-001.md) | The pinned public S3 schedule and today's scoreboard supported Phase 0. The checked-in Elo replay input has 296 current-season finals across all 30 teams; the later release audit observed 311 usable finals. All eight December 1
finals were available in the schedule by 06:35:38 UTC on December 2. Twenty
seconds later the scoreboard still showed Minnesota–Portland in progress
while the ID-specific box score already showed the final. The [release
audit](../tasks/NBA-005.md) preserves those distinct capture times. This is current-season evidence, with no verified historical season service or final-publication log. | Public reads are an accessibility fact. The feed does not establish rights to refresh, train from or distribute historical statistics for Phase 1. |
| [SportsDataIO historical offerings](https://sportsdata.io/developers) and [Sportradar historical NBA data](https://developer.sportradar.com/basketball/docs/nba-ig-historical-data) | Commercial options to evaluate if the owner has access. Sportradar documents game feeds back to 2013. SportsDataIO describes modeling use and raw redistribution limits in its [licensing guidance](https://sportsdata.io/help/data-rights-and-licensing-questions). MarketMind has no verified entitlement, completeness check or schedule revision data for either provider. | Confirm rights for ingestion, training, derived outputs and the intended prediction-market use in writing. [Sportradar's public terms](https://developer.sportradar.com/sportradar-updates/page/terms-and-conditions) require express approval for betting-related use. |

The [NBA terms](https://www.nba.com/termsofuse) include attribution,
private noncommercial/news-use limits and restrictions around gambling-linked
use and comprehensive regularly updated databases. An uploader's license label
does not establish what the upstream rights holder permits. The audit did not
establish that any of these sources clears MarketMind's intended use. Record
the owner-approved source and supporting usage terms before releasing its
historical data or derived feature dataset to MM-902.

## Bill Mill technical coverage

The audit joined the schedule and both scores by canonical NBA game ID and
designated team ID. It required final status, validated non-tied integer scores,
and checked duplicates, unmatched rows, Eastern schedule date versus UTC
tipoff, and each team's count. Expected counts use 30 teams playing 82 games
each, with the Cup championship and other non-regular-season game types
outside the cohort.

| Season | Dates | Expected/usable games | Teams at 82 games | Source neutral flags |
| --- | --- | ---: | ---: | ---: |
| 2021–22 | 2021-10-19 to 2022-04-10 | 1,230 / 1,230 | 30 | 0 |
| 2022–23 | 2022-10-18 to 2023-04-09 | 1,230 / 1,230 | 30 | 0 |
| 2023–24 | 2023-10-24 to 2024-04-14 | 1,230 / 1,230 | 30 | 0 |
| 2024–25 | 2024-10-22 to 2025-04-13 | 1,230 / 1,230 | 30 | 5 |
| 2025–26 | 2025-10-21 to 2026-04-12 | 1,230 / 1,230 | 30 | 5 |

The audit found no duplicate game IDs, unmatched team score records, missing
join fields, ties or tipoff/date discrepancies within the selected cohort.
Venue coverage describes the archive's flag. Its descriptive accuracy and
availability at each historic cutoff require separate evidence.

The schedule flags Mexico City and Paris games as non-neutral in both
2022–23 and 2023–24, including NBA game IDs `0022200439`, `0022200678`,
`0022300172` and `0022300527`. The archive's arena information and the
league's published schedules identify those off-home venues. Two 2023–24
Las Vegas Cup games also carry a false flag in the archive. Preserve the
raw values in the source evidence and treat unresolved flags as unknown
when preparing feature inputs. [2022–23 NBA schedule announcement](https://www.nba.com/news/nba-unveils-2022-23-regular-season-schedule)
and [2023–24 NBA schedule announcement](https://pr.nba.com/2023-24-nba-regular-season-schedule/).

### Evidence inventory

The public objects were accessible at the audit observation on December 3,
2026, at approximately 20:03 UTC. Resolve each year and table through the
[publisher's inventory](https://basketball-data.billmill.org/nba/metadata.json).
The object path shape is
`nba/stats/<table>/season=<end_year>/data.parquet`. These objects can be
replaced upstream. Pin their bytes by digest when reproducing the audit.

| End year | `schedule` SHA-256 | `team_game_logs` SHA-256 |
| --- | --- | --- |
| 2022 | `4c488653b3be47252e5a1e7d2b8787928bb49604bc2eefb2ed9671483c9730eb` | `ebfe309962d4d6c31550b25f4d2816d341946f8c2d6e58246faad237ba63f99c` |
| 2023 | `4231cadf223096b101f953c2d5fd49539a706af492c067648e8a21b896ec7b71` | `bd3b4a9f745249c970970beffd27813ce2ed7e235a9df20228fde042535a6c43` |
| 2024 | `5dc2a68455d7de26e72f4a6917edb8f6110fb90fa7dc72c316a91cd33c3796c1` | `25abfb7b0d94034193c7d848515ff8b70346e7fe07cf26694ca4936bc4b332c6` |
| 2025 | `c45aad8cd05b807f8a788f072f5ed355799846f5a5f275ab982ed23c839eb5c6` | `eb3d357ecf0914211c3d62bfd56a020fd61c4853efa925949a4ad9cf0b570397` |
| 2026 | `e1e69a838d2663ba1d4a303893aeff8d513beff7411ebd8199af8adf30130609` | `78cb539ad03d9facac58837f0d1938e734fcd62b35d6e5f86206a570c645b2e3` |

To reproduce coverage on authorized local copies, place the two files per
season under the names `schedule-<end_year>.parquet` and
`team_game_logs-<end_year>.parquet`. Use the existing dashboard environment,
which includes PyArrow, and run the [offline audit script](../../scripts/audit_bill_mill.py).

```sh
python scripts/audit_bill_mill.py /path/to/local/archive
```

The audit selects the `002` regular-season
game IDs in each table. It requires unique schedule IDs, one matching score
row per designated team, no additional score row, positive untied integer
points, matching Eastern league dates and a UTC timestamp whose Eastern date
is the scheduled date. It totals the retained game IDs and both teams'
appearances by season and checks for score-only games. Check the accuracy of
the neutral flags separately with venue evidence.

For a source approved for the project, the proposed Bill Mill mapping is
`game_date` to `schedule_date`, `start_time` to `tipoff_utc`, and the
designated home and away `team_id` values and their joined `pts` to the
corresponding sides and scores. Keep the original URLs and hashes of both
tables in the acquisition evidence referenced by the normalized snapshot.
Supply neither historical schedule snapshots nor result-publication timestamps
from these late captures. Join separate dated evidence for those fields when
available. The [input contract](MM-901-CONTRACT.md) accepts saved normalized
JSON once that evidence is available.

Kaggle package details came from the publisher's metadata API. [Eoin](https://www.kaggle.com/api/v1/datasets/view/eoinamoore/historical-nba-data-and-player-box-scores),
[Wyatt](https://www.kaggle.com/api/v1/datasets/view/wyattowalsh/basketball),
[Nathan](https://www.kaggle.com/api/v1/datasets/view/nathanlauga/nba-games).

## Phase 2

Evaluate pace, possessions, offensive and defensive rating, effective field
goal percentage, turnovers, offensive rebounds and free throw rate from prior
games first. Bill Mill publishes advanced team logs and ESPN-derived four
factors, with distinct field definitions and update histories. Validate
definitions against the [NBA Stats glossary](https://www.nba.com/stats/help/glossary),
check missing values and reproduction against raw components, and keep
provider corrections visible in the audit trail.

The archive also has player game logs, box scores, rotations and separate
daily roster/injury series with much narrower timestamped coverage. Prior-game
minutes and performance can be candidates where their publication is
defensible. Target-game starters, availability, injuries and lineup data need
historical snapshots with publication and observation times. A final box
score, DNP or season-end roster cannot establish what was known pregame.
Check player/team ID crosswalks, transfers, missing rows and coverage near the
cutoff before evaluating those inputs. See the
[archive data dictionary](https://github.com/llimllib/nba_data/blob/main/docs/DATA_DICTIONARY.md).
