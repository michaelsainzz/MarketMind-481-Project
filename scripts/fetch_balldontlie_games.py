"""Save a complete historical BALLDONTLIE Games capture and its request manifest."""

from __future__ import annotations

import argparse
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from http.client import HTTPException
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener


ENDPOINT = "https://api.balldontlie.io/v1/games"
CAPTURE_SCHEMA = "balldontlie-games-capture-v2"
PAGE_SIZE = 100
MAX_PAGES = 30
MAX_BYTES = 4 * 1024 * 1024
MIN_REQUEST_INTERVAL = 12.1  # No more than five requests per rolling minute.
RETRY_STATUSES = {408, 429, 500, 502, 503, 504}
MAX_ATTEMPTS = 3
MAX_RETRY_AFTER = 60
ENV_KEY = "BALLDONTLIE_API_KEY"


class CaptureError(Exception):
    """A request or response could not produce a complete capture."""


class NoRedirect(HTTPRedirectHandler):
    """Keep the authorization header on the requested API origin."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _game_url(season: int, stream: str, cursor: int | None) -> str:
    params = [("seasons[]", season), ("season_type", stream), ("per_page", PAGE_SIZE)]
    if cursor is not None:
        params.append(("cursor", cursor))
    return f"{ENDPOINT}?{urlencode(params)}"


class GamesClient:
    def __init__(
        self, key: str, *, opener=None, clock=time.monotonic, sleep=time.sleep, now=_utc_now
    ):
        self._key = key
        self._opener = opener if opener is not None else build_opener(NoRedirect()).open
        self._clock = clock
        self._sleep = sleep
        self._now = now
        self._next_request = 0.0

    def fetch(self, url: str) -> tuple[bytes, str]:
        request = Request(url, headers={"Authorization": self._key, "Accept": "application/json"})
        delay = 0.0
        for attempt in range(MAX_ATTEMPTS):
            remaining = max(self._next_request - self._clock(), delay)
            if remaining > 0:
                self._sleep(remaining)
            self._next_request = self._clock() + MIN_REQUEST_INTERVAL
            try:
                with self._opener(request, timeout=30) as response:
                    content = response.read(MAX_BYTES + 1)
                if len(content) > MAX_BYTES:
                    raise CaptureError("BALLDONTLIE Games response exceeded the capture size limit")
                return content, self._now().isoformat()
            except HTTPError as exc:
                status = exc.code
                retry_after = exc.headers.get("Retry-After") if exc.headers is not None else None
                exc.close()
                if status not in RETRY_STATUSES or attempt == MAX_ATTEMPTS - 1:
                    raise CaptureError(f"BALLDONTLIE Games request failed with HTTP {status}") from None
                delay = self._retry_wait(retry_after)
            except (URLError, TimeoutError, ConnectionError, HTTPException):
                if attempt == MAX_ATTEMPTS - 1:
                    raise CaptureError("BALLDONTLIE Games connection failed after three attempts") from None
                delay = 0.0
        raise AssertionError("request loop did not terminate")

    def _retry_wait(self, header: str | None) -> float:
        if header is None:
            return 0.0
        try:
            wait = int(header)
        except ValueError:
            try:
                stamp = parsedate_to_datetime(header)
                wait = max(0.0, (stamp - self._now()).total_seconds())
            except (ValueError, TypeError, OverflowError):
                raise CaptureError("BALLDONTLIE returned an invalid Retry-After header") from None
        if not 0 <= wait <= MAX_RETRY_AFTER:
            raise CaptureError("BALLDONTLIE Retry-After is outside the bounded retry window")
        return wait


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise CaptureError("BALLDONTLIE Games response repeated a JSON field")
        result[key] = value
    return result


def _next_cursor(content: bytes) -> int | None:
    try:
        payload = json.loads(content, object_pairs_hook=_unique_pairs)
    except (UnicodeDecodeError, ValueError):
        raise CaptureError("BALLDONTLIE Games response was not valid JSON") from None
    if (
        not isinstance(payload, dict)
        or not isinstance(payload.get("data"), list)
        or len(payload["data"]) > PAGE_SIZE
        or not isinstance(payload.get("meta"), dict)
        or type(payload["meta"].get("per_page")) is not int
        or payload["meta"]["per_page"] != PAGE_SIZE
    ):
        raise CaptureError("BALLDONTLIE Games response lacked its expected page data or metadata")
    cursor = payload["meta"].get("next_cursor")
    if cursor is not None and (
        type(cursor) is not int or cursor <= 0 or not payload["data"]
    ):
        raise CaptureError("BALLDONTLIE Games response contained invalid continuation metadata")
    return cursor


def _capture_stream(
    client: GamesClient, directory: Path, season: int, stream: str
) -> list[dict[str, str]]:
    pages = []
    seen_cursors = set()
    cursor = None
    for index in range(1, MAX_PAGES + 1):
        url = _game_url(season, stream, cursor)
        content, observed_at = client.fetch(url)
        cursor = _next_cursor(content)
        filename = f"{stream}-{index:04}.json"
        (directory / filename).write_bytes(content)
        pages.append({"path": filename, "url": url, "observed_at": observed_at})
        if cursor is None:
            return pages
        if cursor in seen_cursors:
            raise CaptureError(f"BALLDONTLIE repeated a {stream} cursor for season {season}")
        seen_cursors.add(cursor)
    raise CaptureError(f"BALLDONTLIE exceeded {MAX_PAGES} pages for {season} {stream}")


def capture_games(client: GamesClient, seasons: list[int], output: Path) -> None:
    if output.exists() or output.is_symlink():
        raise CaptureError("output directory already exists")
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".balldontlie-", dir=output.parent) as temporary:
        stage = Path(temporary) / "capture"
        stage.mkdir(mode=0o700)
        for season in seasons:
            directory = stage / str(season)
            directory.mkdir()
            regular = _capture_stream(client, directory, season, "regular")
            streams = {"regular": regular}
            if season >= 2023:
                streams["ist"] = _capture_stream(client, directory, season, "ist")
            manifest = {
                "schema_version": CAPTURE_SCHEMA,
                "season": season,
                "synthetic": False,
                "streams": streams,
            }
            body = json.dumps(manifest, indent=2) + "\n"
            (directory / "capture.json").write_text(body, encoding="utf-8")
        if output.exists() or output.is_symlink():
            raise CaptureError("output directory was created during capture")
        stage.rename(output)


def _read_key(key_file: Path | None) -> str:
    try:
        value = key_file.read_text(encoding="utf-8") if key_file else os.getenv(ENV_KEY, "")
    except (OSError, UnicodeDecodeError):
        raise CaptureError("unable to read the requested BALLDONTLIE key file") from None
    key = value.strip()
    if not key or not key.isascii() or not key.isprintable() or any(c.isspace() for c in key):
        raise CaptureError(f"provide a BALLDONTLIE key via --key-file or {ENV_KEY}")
    return key


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--season", type=int, action="append", required=True, help="repeat the NBA season start year"
    )
    parser.add_argument("--output", type=Path, required=True, help="new capture directory")
    parser.add_argument("--key-file", type=Path, help=f"read the token from this file instead of {ENV_KEY}")
    args = parser.parse_args(argv)
    if not 1 <= len(args.season) <= 5 or len(set(args.season)) != len(args.season):
        parser.error("choose one to five distinct seasons")
    if any(not 2021 <= year <= _utc_now().year for year in args.season):
        parser.error("seasons must be start years from 2021 through the current year")
    try:
        capture_games(GamesClient(_read_key(args.key_file)), args.season, args.output)
    except (CaptureError, OSError) as exc:
        print(f"Capture failed. {exc}", file=sys.stderr)
        return 1
    print(f"Saved BALLDONTLIE captures in {args.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
