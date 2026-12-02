"""Small JSON reader used by the source adapters.

The adapters accept an injectable ``fetch`` callable so tests and replays can
run offline. This module is the only place that opens a public HTTP connection.
It performs read-only GET requests and sends no credentials.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .models import DataError


Fetcher = Callable[..., "tuple[dict[str, Any], datetime]"]

USER_AGENT = "MarketMind/0.1 (CPSC 481 course project; read-only public data)"


def fetch_json(url: str, *, timeout: float = 20.0) -> tuple[dict[str, Any], datetime]:
    """Read one public JSON document and return it with the observation time.

    The timestamp is captured after the response body is read. It records when
    we fetched the document, not when the publisher last changed it.
    """
    request = Request(url, headers={"Accept": "application/json", "User-Agent": USER_AGENT})
    try:
        with urlopen(request, timeout=timeout) as response:
            status = getattr(response, "status", 200)
            body = response.read()
    except (HTTPError, URLError, TimeoutError, OSError) as exc:
        raise DataError(f"Could not fetch {url}: {exc}") from exc

    observed_at = datetime.now(timezone.utc)
    if status != 200:
        raise DataError(f"Could not fetch {url}: HTTP {status}")
    try:
        payload = json.loads(body)
    except (UnicodeError, ValueError) as exc:
        raise DataError(f"Could not parse JSON from {url}") from exc
    if not isinstance(payload, dict):
        raise DataError(f"Expected a JSON object from {url}")
    return payload, observed_at
