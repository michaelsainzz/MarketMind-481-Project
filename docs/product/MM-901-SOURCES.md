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

## Source-use follow-up on PR #15

The archived Bill Mill files remain audit evidence. The publisher's own
[archive note](https://notes.billmill.org/NBA_Stats/NBA_data.html) describes
the collection without granting project use. The underlying
[NBA terms](https://www.nba.com/termsofuse) have a private noncommercial
provision and separate restrictions, including gambling-linked use.
The [NBA Stats FAQ](https://www.nba.com/stats/help/faq) says its statistics
are unavailable as academic or personal downloads. A grant covering this
specific team training and derived-data handoff was not verified. Copyright
in an individual game fact and authorization to acquire and use a compiled
feed are separate questions.

| Route | Permission and technical disposition |
| --- | --- |
| BALLDONTLIE Games | Section 6 expressly permits lawfully retrieved data for ML training, backtesting and derived products within the provider's grant. Section 11 reserves third-party rights. Scope the acquisition to factual game fields. The Games endpoint is on the free tier and requires an account key. An unauthenticated request returned 401. An authorized free-key capture passed the four-season strict cohort checks below. Its documented integer game ID is provider-specific. The approved offline Phase 1 design uses namespaced provider game IDs and canonical NBA team identities. Cross-phase joins still need a permitted mapping. The Games response does not establish historical schedule revisions or when finals became available. [Terms](https://www.balldontlie.io/terms.html), [NBA API](https://nba.balldontlie.io/), [schema](https://www.balldontlie.io/openapi/nba.yml) |
| Sportradar NBA | The documented schedule carries the official NBA game ID in `reference`, scheduled UTC time and game fields. Historical coverage starts in 2013. Section 2.1 explicitly requires prior written consent for prediction-market use of data or outputs. Standard trial access supports evaluation of the service. A production historical entitlement with the project's intended use in writing would provide the most direct canonical-ID route. The public NBA/Kalshi agreement describes data access for Kalshi's markets. It gives no verified access grant to MarketMind. [Historical feed](https://developer.sportradar.com/basketball/docs/nba-ig-historical-data), [ID reference](https://developer.sportradar.com/basketball/docs/nba-ig-id-handling), [terms](https://developer.sportradar.com/sportradar-updates/page/terms-and-conditions), [Kalshi announcement](https://news.kalshi.com/p/kalshi-and-the-nba-are-partnering) |
| SportsDataIO and SportStatsAPI | SportsDataIO documents multi-season historical data and scoped licenses for modeling and decision support. Its free Discovery Lab provides the last season. SportStatsAPI describes a licensed upstream feed and permits internal models under its terms. Its free NBA plan covers the current season. Both routes need verified multi-season access, applicable terms and a canonical identity check. [SportsDataIO licensing](https://sportsdata.io/help/data-rights-and-licensing-questions), [Discovery Lab](https://discoverylab.sportsdata.io/personal-use-apis/nba), [SportStatsAPI NBA](https://sportstatsapi.com/nba-api/), [SportStatsAPI terms](https://sportstatsapi.com/legal/terms/) |
| STAT-API, Rolling Insights and DunkAPI | STAT-API documents NBA game identities and private modeling. Its ordinary personal tiers exclude team use. Rolling Insights advertises historical CSVs for personal analysis, with team and prediction-market rights unverified. DunkAPI permits internal model use but identifies ESPN upstream and preserves applicable third-party limits. None supplied verified access and permissions for this team's complete cohort. [STAT-API dictionary](https://stat-api.com/docs/data-dictionary/nba/), [license FAQ](https://stat-api.com/faq/license/), [Rolling Insights](https://rolling-insights.com/historical-data/), [DunkAPI rights](https://dunkapi.com/docs/timing-and-rights), [upstream](https://dunkapi.com/pricing) |
| Open and academic archives | SportsDataverse labels its ESPN-derived NBA files CC BY 4.0. The upstream permission for this use remains unverified, and its published crosswalk does not include BALLDONTLIE. The ISAR datasets for 2023–24 and 2024–25 contain team logs and official IDs but lack UTC tipoffs, and the package license does not establish upstream NBA feed rights. FiveThirtyEight-derived tables lack canonical NBA IDs and UTC tipoffs. No season-complete Wikidata source was verified. TheSportsDB's free season endpoint returned 15 events, below the required coverage. [SportsDataverse license](https://github.com/sportsdataverse/hoopR-nba-data/blob/main/LICENSE.md), [crosswalk](https://py.sportsdataverse.org/docs/nba/reference/additional/ids-and-crosswalks), [ISAR catalog](https://cran.r-project.org/web/packages/ISAR/index.html), [FiveThirtyEight dataset](https://itemresponsewarehouse.org/tables/fivethirtyeight_nba_1946_2023/), [TheSportsDB API](https://www.thesportsdb.com/docs/api) |

Michael approved BALLDONTLIE game IDs for offline Phase 1 on December 3,
2026. The no-cost intake uses the provider's official API and excludes
unrelated player and odds data. Official NBA game IDs continue to identify
Phase 0. A scoped Sportradar license is the direct alternative if later
work requires a canonical-ID feed. The authorized free Games capture
verified four complete seasons for [the MM-902 handoff](../tasks/MM-902-HANDOFF.md).

## Verified BALLDONTLIE cohort

The API returned 1,230 regular-season rows for each of the five target
seasons. The frozen bundle contains 2021–22, 2023–24, 2024–25 and 2025–26,
with 82 appearances per team. It uses the provider's documented API and
their terms updated October 20, 2026. Section 6 covers the private model
training and evaluation use within the provider's grant. Section 11
reserves independently applicable third-party rights. The model inputs
derive from factual game fields in the authenticated capture.
[BALLDONTLIE terms](https://www.balldontlie.io/terms.html)

### 2021–22 date reconciliation

Nineteen provider calendar dates disagreed with the Eastern date of the
same provider's UTC tipoff. The technical audit found an exact independent
match for every case on designated teams, scheduled UTC time, Eastern date
and final scores using the audited 2021–22 Bill Mill schedule and team
logs. The normalizer uses the approved evidence sidecar to derive each
corrected date from BALLDONTLIE's own authenticated timestamp. The
reconciliation preserves both dates and the capture evidence. Bill
Mill's files serve as corroboration and supply no training field.
The 19-game sidecar SHA-256 is
`89772a56aea4f5a0db27d027423140f8a239aeb941a86da84973dd479ce00b34`.

### 2022–23 exclusion

Eleven December 2, 2022 games lacked scheduled UTC times, and three
other finals had date discrepancies. The documented individual-game
endpoint returned no UTC timestamp in three sampled missing cases.
TheSportsDB's free day feed is capped below the affected slate size and
the audit obtained no usable records from that probe. The separate
historical source review found no permitted replacement for the complete
slate. The strict build excludes the entire season.
[BALLDONTLIE Games documentation](https://nba.balldontlie.io/#games) ·
[TheSportsDB API documentation](https://api.thesportsdb.com/docs/api)
