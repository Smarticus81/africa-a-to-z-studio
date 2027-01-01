import os
import tempfile
import unittest
from unittest.mock import patch

import httpx

from studio.production import providers, queue, render
from studio.store import Store


class NarrationTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {"ELEVENLABS_API_KEY": "fixture-secret"})
        env.start()
        self.addCleanup(env.stop)

    def test_header_cleanup_and_timed_narration(self):
        samples = [
            "  'fixture-secret'\r\n",
            'ELEVENLABS_API_KEY="fixture-secret"',
            "Bearer fixture-secret",
            "xi-api-key: fixture-secret",
        ]
        audio = {"audio_base64": "QQ==", "alignment": {"characters": ["A"]}}
        for value in samples:
            with (
                self.subTest(value=value),
                patch.dict(os.environ, {"ELEVENLABS_API_KEY": value}),
                patch.object(
                    httpx, "post", return_value=httpx.Response(200, json=audio)
                ) as send,
            ):
                self.assertEqual(
                    providers.narrate("A", "stock"), (b"A", audio["alignment"])
                )
                self.assertEqual(
                    send.call_args.kwargs["headers"], {"xi-api-key": "fixture-secret"}
                )
                self.assertTrue(
                    send.call_args.args[0].endswith("/stock/with-timestamps")
                )

    def test_invalid_format_stops_before_request(self):
        with (
            patch.dict(os.environ, {"ELEVENLABS_API_KEY": "key\r\ninvalid"}),
            patch.object(httpx, "post") as send,
        ):
            with self.assertRaisesRegex(
                providers.ProductionError, "ELEVENLABS_API_KEY"
            ):
                providers.narrate("Hello", "stock")
            send.assert_not_called()

    def test_no_provider_error_or_secret_exposure(self):
        for field, reason, action in (
            ("code", "invalid_api_key", "ELEVENLABS_API_KEY"),
            ("status", "missing_permissions", "Text to Speech"),
            ("status", "quota_exceeded", "credit limit"),
            ("code", "detected_unusual_activity", "unusual activity"),
            ("code", "model_access_denied", "STUDIO_SPEECH_MODEL"),
            ("code", "voice_access_denied", "narrator"),
            ("code", "unknown-secret", "authorize"),
        ):
            res = httpx.Response(
                401, json={"detail": {field: reason, "message": "fixture-secret"}}
            )
            with (
                self.subTest(reason=reason),
                self.assertLogs(providers.logger) as logs,
                patch.object(httpx, "post", return_value=res) as send,
            ):
                with self.assertRaisesRegex(
                    providers.ProductionError, action
                ) as raised:
                    providers.narrate("private script", "stock")
                send.assert_called_once()
                output = str(raised.exception) + str(logs.output)
                self.assertNotIn("secret", output)
                self.assertNotIn("private script", output)

    def test_legacy_401_check_is_read_only_and_runs_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(tmp)
            queue.init(store)
            message = "Narration returned HTTP 401. Check the provider account, credits and configured model."
            with store.connect() as db:
                db.execute(
                    "INSERT INTO productions VALUES ('a','film','script','warm','paused','scene one',?,1)",
                    (message,),
                )
            denial = httpx.Response(401, json={"detail": {"status": "invalid_api_key"}})
            with (
                patch.object(httpx, "get", return_value=denial) as read,
                patch.object(httpx, "post") as send,
            ):
                render.diagnose_paused_narration(store)
                render.diagnose_paused_narration(store)
                read.assert_called_once()
                self.assertEqual(
                    read.call_args.args[0],
                    "https://api.elevenlabs.io/v1/user/subscription",
                )
                send.assert_not_called()
            with store.connect() as db:
                row = db.execute("SELECT * FROM productions WHERE id='a'").fetchone()
            self.assertEqual(row["state"], "paused")
            self.assertIn("ELEVENLABS_API_KEY", row["error"])

    def test_restricted_key_does_not_require_user_read(self):
        denial = httpx.Response(401, json={"detail": {"status": "missing_permissions"}})
        with patch.object(httpx, "get", return_value=denial):
            message = providers.check_voice_account()
        self.assertIn("Text to Speech", message)
        self.assertNotIn("User read", message)
