"""Small JSON reader used by the source adapters.

The adapters accept an injectable ``fetch`` callable so tests and replays can
run offline. This module is the only place that opens a public HTTP connection.
It performs read-only GET requests and sends no credentials.

HTTPS uses certifi's CA bundle when it is installed (it is a declared dashboard
dependency), because some Python builds, such as the python.org macOS
installer, ship without a usable system trust store. ``SSL_CERT_FILE`` or
``SSL_CERT_DIR``, when set, keep the standard OpenSSL behavior instead.
"""

from __future__ import annotations

from datetime import datetime, timezone
from functools import lru_cache
import json
import os
import ssl
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .models import DataError


Fetcher = Callable[..., "tuple[dict[str, Any], datetime]"]

USER_AGENT = "MarketMind/0.1 (CPSC 481 course project; read-only public data)"


@lru_cache(maxsize=1)
def tls_context() -> ssl.SSLContext:
    """A verifying TLS context: certifi's CA bundle unless the environment names one."""
    if os.environ.get("SSL_CERT_FILE") or os.environ.get("SSL_CERT_DIR"):
        return ssl.create_default_context()
    try:
        import certifi
    except ImportError:
        return ssl.create_default_context()
    return ssl.create_default_context(cafile=certifi.where())


def fetch_json(url: str, *, timeout: float = 20.0) -> tuple[dict[str, Any], datetime]:
    """Read one public JSON document and return it with the observation time.

    The timestamp is captured after the response body is read. It records when
    we fetched the document, not when the publisher last changed it.
    """
    request = Request(url, headers={"Accept": "application/json", "User-Agent": USER_AGENT})
    try:
        with urlopen(request, timeout=timeout, context=tls_context()) as response:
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
