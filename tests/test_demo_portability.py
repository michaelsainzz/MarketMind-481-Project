"""A fresh clone runs the full demo: bundled MM-902 model and verifiable HTTPS."""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

import certifi
import streamlit as st
from streamlit.testing.v1 import AppTest

from marketmind_dashboard import experimental, fetching


APP = Path(__file__).resolve().parents[1] / "app.py"


class TlsContextTest(unittest.TestCase):
    def setUp(self):
        fetching.tls_context.cache_clear()
        self.addCleanup(fetching.tls_context.cache_clear)

    def test_uses_certifi_bundle_by_default(self):
        with (patch.dict(os.environ, {}, clear=False),
              patch.object(fetching.ssl, "create_default_context") as create):
            os.environ.pop("SSL_CERT_FILE", None)
            os.environ.pop("SSL_CERT_DIR", None)
            fetching.tls_context()
        create.assert_called_once_with(cafile=certifi.where())

    def test_environment_trust_store_takes_precedence(self):
        for name in ("SSL_CERT_FILE", "SSL_CERT_DIR"):
            fetching.tls_context.cache_clear()
            with (self.subTest(name=name), patch.dict(os.environ, {name: "/somewhere"}),
                  patch.object(fetching.ssl, "create_default_context") as create):
                fetching.tls_context()
            create.assert_called_once_with()

    def test_default_context_still_verifies_certificates(self):
        context = fetching.tls_context()
        self.assertEqual(context.verify_mode, fetching.ssl.CERT_REQUIRED)
        self.assertTrue(context.check_hostname)

    def test_fetch_json_passes_the_context(self):
        class Response(io.BytesIO):
            status = 200

        with patch.object(fetching, "urlopen", return_value=Response(json.dumps({"ok": 1}).encode())) as opened:
            payload, _ = fetching.fetch_json("https://example.invalid/data.json")
        self.assertEqual(payload, {"ok": 1})
        self.assertIs(opened.call_args.kwargs["context"], fetching.tls_context())


class BundledModelDashboardTest(unittest.TestCase):
    def test_replay_shows_the_experimental_forecast_without_configuration(self):
        st.cache_resource.clear()
        self.addCleanup(st.cache_resource.clear)
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop(experimental.ARTIFACT_ENV, None)
            app = AppTest.from_file(str(APP), default_timeout=20).run()
        self.assertFalse(app.exception)
        metrics = {m.label: m.value for m in app.metric}
        self.assertEqual(metrics["Cleveland Cavaliers · experimental"], "59.7%")
        self.assertEqual(metrics["Indiana Pacers · experimental"], "40.3%")
        captions = " ".join(c.value for c in app.caption)
        self.assertIn("freeze " + experimental.REVIEWED_FREEZE_ID[:16], captions)


if __name__ == "__main__":
    unittest.main()
