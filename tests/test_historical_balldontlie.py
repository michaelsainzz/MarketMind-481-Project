"""Offline tests using synthetic BALLDONTLIE Games captures."""

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from marketmind_dashboard import historical
from marketmind_dashboard.historical_balldontlie import CAPTURE_VERSION, GAMES_URL, normalize_balldontlie
from marketmind_dashboard.models import DataError


FIRST_TIME = "2026-05-01T12:00:00Z"
LAST_TIME = "2026-05-01T12:01:00Z"


def game(provider_id, day, **extras):
    return {
        "id": provider_id, "date": day, "season": 2025, "status": "Final",
        "postseason": False, "postponed": False,
        "home_team_score": 108, "visitor_team_score": 99,
        "datetime": f"{day}T23:30:00.000Z",
        "home_team": {"id": 1, "abbreviation": "ATL"},
        "visitor_team": {"id": 2, "abbreviation": "BOS"},
        **extras,
    }


def page(stream, name, observed_at=FIRST_TIME, *, cursor=None, season=2025):
    url = f"{GAMES_URL}?seasons%5B%5D={season}&season_type={stream}&per_page=2"
    if cursor is not None:
        url += f"&cursor={cursor}"
    return {"url": url, "path": f"{name}.json", "observed_at": observed_at}


class BallDontLieCaptureTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        early = game(101, "2025-10-29")
        semifinal = game(102, "2025-12-13", ist_stage="East Semifinal",
                         datetime="2025-12-14T00:30:00Z", status_state="final")
        cup = game(201, "2025-12-16", ist_stage="Championship", status_state="final",
                   home_team={"abbreviation": "NYK"}, visitor_team={"abbreviation": "SAS"})
        self.responses = {
            "one": {"data": [early, semifinal], "meta": {"per_page": 2, "next_cursor": 2}},
            "two": {"data": [], "meta": {"per_page": 2}},
            "cup": {"data": [semifinal, cup], "meta": {"per_page": 2}},
        }
        self.capture = {
            "schema_version": CAPTURE_VERSION, "season": 2025, "synthetic": True,
            "streams": {"regular": [page("regular", "one"), page("regular", "two", LAST_TIME, cursor=2)],
                        "ist": [page("ist", "cup", LAST_TIME)]},
        }

    def normalize(self):
        self.write_capture()
        return normalize_balldontlie(self.root / "capture.json")

    def write_capture(self):
        for name, payload in {"capture": self.capture, **self.responses}.items():
            (self.root / f"{name}.json").write_text(json.dumps(payload), encoding="utf-8")

    def _build(self, normalized, name):
        path = self.root / f"{name}.json"
        path.write_text(json.dumps(normalized), encoding="utf-8")
        result = self.root / name
        manifest = historical.build_dataset([path], result)
        rows = [json.loads(line) for line in (result / "features.jsonl").read_text().splitlines()]
        labels = [json.loads(line) for line in (result / "labels.jsonl").read_text().splitlines()]
        return manifest, rows, labels

    def test_v2_cli_build_preserves_provenance_and_regular_ist_games(self):
        self.write_capture()
        normalized = self.root / "normalized.json"
        result = historical.main([
            "normalize-balldontlie", "--capture", str(self.root / "capture.json"),
            "--output", str(normalized),
        ])
        self.assertEqual(result, 0)
        payload = json.loads(normalized.read_text())
        self.assertTrue(payload["synthetic"])
        self.assertEqual(payload["schema_version"], "nba-history-input-v2")
        self.assertEqual([row["game_id"] for row in payload["games"]], ["balldontlie:101", "balldontlie:102"])
        self.assertEqual(payload["games"][-1]["schedule_date"], "2025-12-13")
        self.assertEqual(payload["games"][-1]["tipoff_utc"], "2025-12-14T00:30:00+00:00")
        self.assertNotIn("schedule", payload)
        self.assertIsNone(payload["games"][-1]["is_neutral"])
        self.assertNotIn("result_available_at", payload["games"][-1])
        artifacts = payload["source"]["artifacts"]
        for entry, name in zip(artifacts, ("one", "two", "cup"), strict=True):
            self.assertEqual(entry["sha256"], sha256((self.root / f"{name}.json").read_bytes()).hexdigest())
        self.assertEqual(artifacts[0]["observed_at"], "2026-05-01T12:00:00+00:00")
        self.assertEqual(artifacts[1]["observed_at"], "2026-05-01T12:01:00+00:00")
        reconciliation = payload["source"]["reconciliation"]
        self.assertEqual(reconciliation["cross_stream_duplicates"], 1)
        self.assertEqual(reconciliation["exclusions"][0]["game_id"], "balldontlie:201")
        self.assertTrue(reconciliation["exclusions"][0]["evidence_url"].endswith("0062500001"))
        manifest, rows, labels = self._build(payload, "dataset")
        self.assertEqual(manifest["dataset_schema_version"], "nba-history-dataset-v2")
        self.assertEqual(manifest["game_id_namespace"], "balldontlie")
        self.assertEqual(manifest["coverage_status"], "synthetic")
        self.assertEqual(next(iter(manifest["sources"].values()))["artifacts"], artifacts)
        self.assertEqual(next(iter(manifest["sources"].values()))["reconciliation"], reconciliation)
        self.assertEqual(manifest["coverage"]["2025-26"]["feature_rows"], 2)
        self.assertEqual(manifest["missing_feature_counts"]["home_rest_days"], 2)
        self.assertEqual([row["game_id"] for row in rows], [row["game_id"] for row in labels])

    def test_elo_v2_matches_v1_and_the_namespaces_cannot_mix(self):
        provider = self.normalize()
        canonical = deepcopy(provider)
        canonical["schema_version"] = "nba-history-input-v1"
        canonical.pop("game_id_namespace")
        for index, row in enumerate(canonical["games"], 1):
            row["game_id"] = f"00225{index:05d}"
        v1, v1_rows, _ = self._build(canonical, "canonical")
        v2, v2_rows, _ = self._build(provider, "provider")
        self.assertNotIn("game_id_namespace", v1)
        self.assertEqual(v1["elo_model_version"], v2["elo_model_version"])
        self.assertIsNotNone(v2_rows[-1]["features"]["elo_home_win_probability"])
        self.assertEqual([row["features"] for row in v1_rows], [row["features"] for row in v2_rows])
        self.assertEqual([row["forecast_cutoff_utc"] for row in v1_rows],
                         [row["forecast_cutoff_utc"] for row in v2_rows])
        with self.assertRaisesRegex(DataError, "namespaces cannot share"):
            historical.build_dataset([self.root / "canonical.json", self.root / "provider.json"],
                                     self.root / "mixed")

    def test_requires_complete_cursor_chain_and_stable_filters(self):
        original = deepcopy(self.capture)
        self.capture["streams"]["regular"].pop()
        with self.assertRaisesRegex(DataError, "every page through the terminal cursor"):
            self.normalize()
        self.capture = deepcopy(original)
        self.capture["streams"]["regular"][1] = page("regular", "two", LAST_TIME, cursor=3)
        with self.assertRaisesRegex(DataError, "cursor chain"):
            self.normalize()
        self.capture = deepcopy(original)
        self.capture["streams"]["ist"][0] = page("regular", "cup", LAST_TIME)
        with self.assertRaisesRegex(DataError, "match the season and stream"):
            self.normalize()
        self.capture = deepcopy(original)
        self.capture["streams"]["ist"][0]["url"] += "&api_key=example"
        with self.assertRaisesRegex(DataError, "only pagination parameters"):
            self.normalize()

    def test_conflicting_cross_stream_or_duplicate_within_stream_fails_closed(self):
        original = deepcopy(self.responses)
        self.responses = deepcopy(original)
        self.responses["cup"]["data"][0] = {**self.responses["cup"]["data"][0], "home_team_score": 111}
        with self.assertRaisesRegex(DataError, "conflicting.*regular and IST"):
            self.normalize()
        self.responses = deepcopy(original)
        self.responses["two"]["data"] = self.responses["one"]["data"][:1]
        with self.assertRaisesRegex(DataError, "duplicate BALLDONTLIE game ID"):
            self.normalize()

    def test_postponed_nonfinal_missing_tipoff_or_bad_utc_are_rejected(self):
        row = self.responses["one"]["data"][0]
        for field, value, error in [
            ("postponed", True, "not postponed"),
            ("postseason", True, "not postseason"),
            ("status", "4th Qtr", "must be final"),
            ("datetime", None, "tipoff_utc"),
            ("datetime", "2025-10-29T19:30:00-04:00", "UTC"),
            ("home_team_score", 99, "distinct positive integers"),
        ]:
            with self.subTest(field=field, value=value):
                old = row[field]
                row[field] = value
                with self.assertRaisesRegex(DataError, error):
                    self.normalize()
                row[field] = old

    def test_each_final_must_already_have_occurred_at_its_page_capture(self):
        self.capture["streams"]["regular"][0]["observed_at"] = "2025-10-29T21:00:00Z"
        with self.assertRaisesRegex(DataError, "final source observation must follow tipoff"):
            self.normalize()

    def test_historical_cup_final_excluded_using_documented_date_and_teams(self):
        self.capture["season"] = 2024
        self.capture["streams"] = {
            "regular": [page("regular", "one", season=2024)],
            "ist": [page("ist", "cup", season=2024)],
        }
        self.responses["one"] = {"data": [game(110, "2024-11-02", season=2024)], "meta": {"per_page": 2}}
        self.responses["cup"]["data"] = [
            game(190, "2024-12-17", season=2024,
                 home_team={"abbreviation": "OKC"}, visitor_team={"abbreviation": "MIL"}),
            game(180, "2024-12-14", season=2024),
        ]
        normalized = self.normalize()
        self.assertEqual([row["game_id"] for row in normalized["games"]], ["balldontlie:110", "balldontlie:180"])
        self.assertTrue(normalized["source"]["reconciliation"]["exclusions"][0]["evidence_url"].endswith("0062400001"))

    def test_non_synthetic_capture_requires_complete_team_counts(self):
        # Exercise the real-input gate using the deliberately tiny synthetic capture.
        self.capture["synthetic"] = False
        with self.assertRaisesRegex(DataError, "2/1230 finals, 30 teams differ from 82 games"):
            self.normalize()

    def _repair(self):
        for response in self.responses.values():
            for row in response["data"]:
                if row["id"] == 102:
                    row["date"] = "2025-12-12"
        return {
            "schema_version": "balldontlie-date-reconciliation-v1",
            "season": 2025,
            "source": {"url": "https://example.invalid/review", "observed_at": "2026-06-01T00:00:00Z"},
            "games": [{
                "game_id": "balldontlie:102",
                "provider_schedule_date": "2025-12-12",
                "tipoff_utc": "2025-12-14T00:30:00Z",
                "evidence_url": "https://example.invalid/independent-evidence/102",
            }],
        }

    def _write_repair(self, sidecar):
        path = self.root / "date-reconciliation.json"
        path.write_text(json.dumps(sidecar), encoding="utf-8")
        self.write_capture()
        return path

    def test_exact_date_repair_preserves_evidence_and_does_not_advance_capture_time(self):
        sidecar = self._repair()
        path = self._write_repair(sidecar)
        with self.assertRaisesRegex(DataError, "NBA Eastern date"):
            self.normalize()
        result_path = self.root / "cli-normalized.json"
        self.assertEqual(historical.main([
            "normalize-balldontlie", "--capture", str(self.root / "capture.json"),
            "--date-reconciliation", str(path), "--output", str(result_path),
        ]), 0)
        payload = json.loads(result_path.read_text())
        self.assertEqual(payload["games"][-1]["schedule_date"], "2025-12-13")
        self.assertEqual(payload["games"][-1]["tipoff_utc"], "2025-12-14T00:30:00+00:00")
        self.assertEqual(payload["source"]["observed_at"], "2026-05-01T12:01:00+00:00")
        self.assertNotIn("schedule", payload)
        manifest, rows, _ = self._build(payload, "repaired")
        self.assertEqual(rows[-1]["cutoff_basis"], "reconstructed_tipoff")
        self.assertEqual(rows[-1]["forecast_cutoff_utc"], "2025-12-13T23:30:00+00:00")
        source = next(iter(manifest["sources"].values()))
        self.assertEqual(source["reconciliation"]["date_repairs"], [{
            **sidecar["games"][0],
            "corrected_schedule_date": "2025-12-13",
            "tipoff_utc": "2025-12-14T00:30:00+00:00",
        }])
        self.assertEqual(source["artifacts"][-1], {
            "kind": "balldontlie_date_reconciliation",
            "url": "https://example.invalid/review",
            "observed_at": "2026-06-01T00:00:00+00:00",
            "sha256": sha256(path.read_bytes()).hexdigest(),
        })

    def test_unused_duplicate_and_stale_date_assertions_fail_closed(self):
        sidecar = self._repair()
        for changes, error in [
            ({"tipoff_utc": "2025-12-14T01:30:00Z"}, "does not match"),
            ({"provider_schedule_date": "2025-12-11"}, "does not match"),
            ({"provider_schedule_date": "2025-12-13"}, "real Eastern date disagreement"),
            ({"evidence_url": "http://example.invalid/evidence"}, "HTTPS"),
        ]:
            with self.subTest(changes=changes):
                variant = deepcopy(sidecar)
                variant["games"][0].update(changes)
                path = self._write_repair(variant)
                with self.assertRaisesRegex(DataError, error):
                    normalize_balldontlie(self.root / "capture.json", path)
        for new_id, error in [
            ("balldontlie:102", "duplicate date reconciliation"),
            ("balldontlie:999", "unused date reconciliations"),
        ]:
            with self.subTest(game_id=new_id):
                variant = deepcopy(sidecar)
                variant["games"].append({**variant["games"][0], "game_id": new_id})
                path = self._write_repair(variant)
                with self.assertRaisesRegex(DataError, error):
                    normalize_balldontlie(self.root / "capture.json", path)

    def test_date_sidecar_cannot_replace_missing_utc(self):
        sidecar = self._repair()
        self.responses["one"]["data"][-1]["datetime"] = None
        path = self._write_repair(sidecar)
        with self.assertRaisesRegex(DataError, "tipoff_utc"):
            normalize_balldontlie(self.root / "capture.json", path)
