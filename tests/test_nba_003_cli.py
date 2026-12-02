"""NBA-003 CLI, run offline. The schedule's final score is SYNTHETIC."""

from __future__ import annotations

import contextlib
import csv
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from marketmind_dashboard import cli, evaluation


def synthetic_schedule(path: Path, *, status: int = 3) -> None:
    def team(code, city, name, score):
        record = {"teamId": 1, "teamTricode": code, "teamCity": city, "teamName": name}
        if status == 3:
            record["score"] = score
        return record

    payload = {"leagueSchedule": {"seasonYear": "2026-27", "gameDates": [{
        "gameDate": "12/01/2026 00:00:00",
        "games": [{
            "gameId": "0022600319",
            "gameDateTimeUTC": "2026-12-02T00:00:00Z",
            "gameStatus": status,
            "gameStatusText": "Final" if status == 3 else "7:00 pm ET",
            "homeTeam": team("CLE", "Cleveland", "Cavaliers", 101),
            "awayTeam": team("IND", "Indiana", "Pacers", 99),
        }],
    }]}}
    path.write_text(json.dumps({
        "source_url": "https://example.invalid/synthetic-schedule.json",
        "observed_at": "2026-12-02T06:00:00+00:00",
        "payload": payload,
    }), encoding="utf-8")


def run(*argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli.main(list(argv))
    return code, out.getvalue(), err.getvalue()


class CliTest(unittest.TestCase):
    def test_replay_snapshot_then_evaluate_and_paper_offline(self):
        with TemporaryDirectory() as directory:
            log = Path(directory) / "observations.csv"
            schedule = Path(directory) / "schedule.json"
            results = Path(directory) / "results.csv"
            synthetic_schedule(schedule)

            code, out, _ = run("snapshot", "--replay", "--log", str(log))
            self.assertEqual(code, 0)
            self.assertIn("Logged 1 replay observation", out)
            self.assertEqual(evaluation.read_observations(log)[0].mode, "replay")

            code, out, _ = run("evaluate", "--log", str(log), "--schedule-file", str(schedule))
            self.assertEqual(code, 0)
            self.assertIn("replay rows skipped: 1", out)
            self.assertIn("Games with a pregame market observation: 0", out)

            code, out, _ = run("evaluate", "--log", str(log), "--schedule-file", str(schedule),
                               "--include-replay", "--out", str(results))
            self.assertEqual(code, 0)
            self.assertIn("Market favorite (higher YES ask) won: 1/1", out)
            self.assertIn("CLE", results.read_text(encoding="utf-8"))

            code, out, _ = run("paper", "--log", str(log), "--schedule-file", str(schedule),
                               "--include-replay")
            self.assertEqual(code, 0)
            self.assertIn("no orders placed", out)
            self.assertIn("Trades: 0", out)  # no forecast yet: nothing to trade

    def test_snapshot_records_after_the_reads_and_keeps_collection_start(self):
        from datetime import datetime, timezone
        from unittest.mock import patch

        from marketmind_dashboard import live
        from tests.test_nba_003_live import fetch_with, scoreboard_payload

        read_at: list[datetime] = []
        real_load = live.load_live_slate

        def slow_slate():
            read_at.append(datetime.now(timezone.utc))
            return real_load(fetch=fetch_with(scoreboard_payload()))

        with TemporaryDirectory() as directory, patch.object(live, "load_live_slate", slow_slate):
            log = Path(directory) / "observations.csv"
            code, _, _ = run("snapshot", "--log", str(log))
            (row,) = evaluation.read_observations(log)
        self.assertEqual(code, 0)
        self.assertLessEqual(row.collection_started_at, read_at[0])
        self.assertGreaterEqual(row.logged_at, read_at[0])

    def test_evaluate_reports_blank_required_timestamps_without_a_traceback(self):
        with TemporaryDirectory() as directory:
            log = Path(directory) / "observations.csv"
            schedule = Path(directory) / "schedule.json"
            synthetic_schedule(schedule)
            run("snapshot", "--replay", "--log", str(log))
            with log.open(newline="", encoding="utf-8") as handle:
                header, original = csv.reader(handle)
            for field in ("logged_at", "tipoff"):
                with self.subTest(field=field):
                    row = original.copy()
                    row[header.index(field)] = ""
                    with log.open("w", newline="", encoding="utf-8") as handle:
                        csv.writer(handle).writerows([header, row])
                    code, _, err = run("evaluate", "--log", str(log), "--schedule-file", str(schedule))
                    self.assertEqual(code, 1)
                    self.assertIn("observations.csv:2 has a malformed row", err)
                    self.assertIn("logged_at and tipoff are required", err)

    def test_non_final_schedule_leaves_games_unresolved(self):
        with TemporaryDirectory() as directory:
            log = Path(directory) / "observations.csv"
            schedule = Path(directory) / "schedule.json"
            synthetic_schedule(schedule, status=1)
            run("snapshot", "--replay", "--log", str(log))
            code, out, _ = run("evaluate", "--log", str(log), "--schedule-file", str(schedule),
                               "--include-replay")
            self.assertEqual(code, 0)
            self.assertIn("Resolved: 0; awaiting a final result: 1", out)

    def test_export_never_overwrites_the_observation_log(self):
        # Issue #8.
        import os

        with TemporaryDirectory() as directory:
            folder = Path(directory)
            log = folder / "observations.csv"
            schedule = folder / "schedule.json"
            synthetic_schedule(schedule)
            run("snapshot", "--replay", "--log", str(log))
            original = log.read_bytes()

            aliases = [log, folder / "." / "observations.csv"]
            link = folder / "link.csv"
            try:
                os.symlink(log, link)
                aliases.append(link)
            except (OSError, NotImplementedError):
                pass  # symlinks need extra privileges on Windows

            cwd = os.getcwd()
            os.chdir(folder)
            try:
                aliases.append(Path("observations.csv"))  # relative alias
                for command in ("evaluate", "paper"):
                    for alias in aliases:
                        with self.subTest(command=command, alias=str(alias)):
                            code, _, err = run(command, "--log", str(log), "--schedule-file",
                                               str(schedule), "--include-replay", "--out", str(alias))
                            self.assertEqual(code, 1)
                            self.assertIn("observation log", err)
                            self.assertEqual(log.read_bytes(), original)
            finally:
                os.chdir(cwd)

            separate = folder / "results.csv"
            for command in ("evaluate", "paper"):
                code, _, _ = run(command, "--log", str(log), "--schedule-file", str(schedule),
                                 "--include-replay", "--out", str(separate))
                self.assertEqual(code, 0)
                self.assertTrue(separate.read_text(encoding="utf-8").startswith("game_id,"))
            self.assertEqual(log.read_bytes(), original)

    def test_missing_inputs_fail_with_a_readable_error(self):
        with TemporaryDirectory() as directory:
            missing = str(Path(directory) / "none.csv")
            code, _, err = run("evaluate", "--log", missing, "--schedule-file", missing)
            self.assertEqual(code, 1)
            self.assertIn("error:", err)
            code, _, err = run("paper", "--edge", "lots", "--log", missing)
            self.assertEqual(code, 1)
            self.assertIn("--edge", err)


if __name__ == "__main__":
    unittest.main()
