"""Offline acquisition checks for BALLDONTLIE Games captures."""

from datetime import UTC, datetime, timedelta
from email.message import Message
from http.client import IncompleteRead
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

from scripts import fetch_balldontlie_games as fetch


OBSERVATION = datetime(2026, 12, 3, 20, tzinfo=UTC)
TEST_KEY = "private-test-placeholder"


def page(game_id, cursor=None):
    payload = {"data": [{"id": game_id}], "meta": {"per_page": 100}}
    if cursor is not None:
        payload["meta"]["next_cursor"] = cursor
    return (json.dumps(payload, indent=1) + "\n").encode()


def http_failure(status, retry_after=None):
    headers = Message()
    if retry_after is not None:
        headers["Retry-After"] = retry_after
    return HTTPError("https://example.invalid", status, TEST_KEY, headers, BytesIO())


class FakeGamesApi:
    def __init__(self, responses):
        self.responses = iter(responses)
        self.requests = []
        self.elapsed = 0.0
        self.delays = []

    def open(self, request, *, timeout):
        self.requests.append((request, self.elapsed, timeout))
        result = next(self.responses)
        if isinstance(result, Exception):
            raise result
        return BytesIO(result)

    def sleep(self, delay):
        self.delays.append(delay)
        self.elapsed += delay

    def client(self):
        return fetch.GamesClient(
            TEST_KEY,
            opener=self.open,
            clock=lambda: self.elapsed,
            sleep=self.sleep,
            now=lambda: OBSERVATION + timedelta(seconds=self.elapsed),
        )


class CaptureTests(unittest.TestCase):
    def test_saves_raw_pages_and_complete_manifest_for_each_stream(self):
        raw_pages = [page(1), page(2, 87), page(3), page(4)]
        api = FakeGamesApi(raw_pages)
        with TemporaryDirectory() as temporary:
            output = Path(temporary) / "captures"
            fetch.capture_games(api.client(), [2022, 2025], output)
            early = json.loads((output / "2022/capture.json").read_text())
            recent = json.loads((output / "2025/capture.json").read_text())
            self.assertEqual(set(early["streams"]), {"regular"})
            self.assertEqual(set(recent["streams"]), {"regular", "ist"})
            self.assertEqual(recent["schema_version"], "balldontlie-games-capture-v2")
            self.assertEqual(recent["season"], 2025)
            self.assertIs(recent["synthetic"], False)
            captured = [
                (year, entry)
                for year, manifest in [(2022, early), (2025, recent)]
                for stream in manifest["streams"].values()
                for entry in stream
            ]
            for raw, (year, entry), (request, elapsed, timeout) in zip(
                raw_pages, captured, api.requests, strict=True
            ):
                self.assertEqual((output / str(year) / entry["path"]).read_bytes(), raw)
                self.assertEqual(entry["url"], request.full_url)
                self.assertEqual(entry["observed_at"], (OBSERVATION + timedelta(seconds=elapsed)).isoformat())
                self.assertEqual(request.get_header("Authorization"), TEST_KEY)
                self.assertEqual(timeout, 30)
                self.assertNotIn(TEST_KEY, entry["url"])
                self.assertEqual(urlsplit(entry["url"]).netloc, "api.balldontlie.io")
            queries = [parse_qs(urlsplit(entry["url"]).query) for _, entry in captured]
            self.assertEqual([query["seasons[]"] for query in queries], [["2022"], ["2025"], ["2025"], ["2025"]])
            self.assertEqual([query["season_type"] for query in queries], [["regular"], ["regular"], ["regular"], ["ist"]])
            self.assertEqual([query.get("cursor") for query in queries], [None, None, ["87"], None])
            self.assertTrue(all(query["per_page"] == ["100"] for query in queries))
        times = [elapsed for _, elapsed, _ in api.requests]
        for start, end in zip(times, times[1:]):
            self.assertGreaterEqual(end - start, 12)

    def test_retry_obeys_provider_delay_and_retries_incomplete_response(self):
        api = FakeGamesApi([http_failure(429, "40"), IncompleteRead(b"partial"), page(1)])
        body, observation = api.client().fetch(fetch.ENDPOINT)
        self.assertEqual(body, page(1))
        self.assertEqual([elapsed for _, elapsed, _ in api.requests], [0, 40, 52.1])
        self.assertEqual(observation, (OBSERVATION + timedelta(seconds=52.1)).isoformat())

    def test_failed_retry_discards_all_partial_captures(self):
        api = FakeGamesApi([page(1), http_failure(503), http_failure(503), http_failure(503)])
        with TemporaryDirectory() as temporary:
            directory = Path(temporary)
            with self.assertRaisesRegex(fetch.CaptureError, "HTTP 503") as error:
                fetch.capture_games(api.client(), [2022, 2023], directory / "final")
            self.assertNotIn(TEST_KEY, str(error.exception))
            self.assertEqual(list(directory.iterdir()), [])
        self.assertEqual(len(api.requests), 4)

    def test_refuses_unauthorized_redirect_and_long_retry_without_retrying(self):
        for status, headers, expected in [
            (401, None, "HTTP 401"),
            (302, None, "HTTP 302"),
            (429, "120", "bounded retry"),
        ]:
            with self.subTest(status=status):
                api = FakeGamesApi([http_failure(status, headers)])
                with self.assertRaisesRegex(fetch.CaptureError, expected) as error:
                    api.client().fetch(fetch.ENDPOINT)
                self.assertNotIn(TEST_KEY, str(error.exception))
                self.assertEqual(len(api.requests), 1)
        handler = fetch.NoRedirect()
        self.assertIsNone(handler.redirect_request(None, None, 302, "", {}, "https://example.invalid"))

    def test_repeated_cursor_or_malformed_json_never_publish(self):
        for responses, message in [
            ([page(1, 87), page(2, 87)], "repeated a regular cursor"),
            ([b'{"data":[],"meta":{},"meta":{}}'], "repeated a JSON field"),
        ]:
            with self.subTest(message=message), TemporaryDirectory() as temporary:
                directory = Path(temporary)
                with self.assertRaisesRegex(fetch.CaptureError, message):
                    fetch.capture_games(FakeGamesApi(responses).client(), [2022], directory / "final")
                self.assertEqual(list(directory.iterdir()), [])

    def test_preserves_an_existing_output_directory(self):
        api = FakeGamesApi([])
        with TemporaryDirectory() as temporary:
            output = Path(temporary) / "captures"
            output.mkdir()
            sentinel = output / "existing"
            sentinel.write_text("private", encoding="utf-8")
            with self.assertRaisesRegex(fetch.CaptureError, "already exists"):
                fetch.capture_games(api.client(), [2022], output)
            self.assertEqual(sentinel.read_text(encoding="utf-8"), "private")
        self.assertFalse(api.requests)


if __name__ == "__main__":
    unittest.main()
