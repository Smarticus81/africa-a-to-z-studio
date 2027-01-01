import os
import tempfile
import unittest
from pathlib import Path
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

    def test_library_plan_denial_uses_same_narrator_through_fal(self):
        voice = queue.NARRATORS["warm"][1]
        denied = httpx.Response(400, json={"detail": {"status": "paid_plan_required"}})
        result = {
            "audio": {"url": "https://example.com/narration.mp3"},
            "timestamps": [
                {"word": "Good", "start": 0.0, "end": 0.3},
                {"word": "morning!", "start": 0.5, "end": 1.2},
            ],
        }
        with (
            tempfile.TemporaryDirectory() as base,
            patch.dict(os.environ, {"FAL_KEY": "fixture"}),
            patch.object(httpx, "post", return_value=denied) as direct,
            patch.object(providers, "fal_request", return_value=result) as send,
            patch.object(
                httpx, "get", return_value=httpx.Response(200, content=b"audio")
            ) as download,
        ):
            for name in ["short", "episode"]:
                folder = Path(base) / name
                folder.mkdir()
                raw, timing = render.record_scene(
                    "Good morning!", voice, folder, folder, lambda _: None
                )
                self.assertEqual(raw, b"audio")
                self.assertEqual("".join(timing["characters"]), "Good morning!")
                self.assertEqual(timing["character_end_times_seconds"][-1], 1.2)
                self.assertEqual(send.call_args.args[1]["voice"], voice)
                self.assertNotIn("headers", download.call_args.kwargs)
            self.assertEqual(send.call_count, 2)
            direct.assert_called_once()

    def test_no_alternate_speech_charge_after_auth_failure_or_for_clones(self):
        with (
            tempfile.TemporaryDirectory() as base,
            patch.dict(os.environ, {"FAL_KEY": "fixture"}),
            patch.object(providers, "fal_request") as send,
        ):
            folder = Path(base) / "short"
            for reason, voice in [
                ("subscription_required", "private-clone"),
                ("missing_permissions", queue.NARRATORS["warm"][1]),
                ("quota_exceeded", queue.NARRATORS["warm"][1]),
            ]:
                with (
                    patch.object(
                        httpx,
                        "post",
                        return_value=httpx.Response(
                            400, json={"detail": {"status": reason}}
                        ),
                    ),
                    self.assertRaises(providers.ProductionError),
                ):
                    render.record_scene("Hello", voice, folder, folder, lambda _: None)
            send.assert_not_called()

    def test_fal_alignment_on_missing_timestamps(self):
        replies = [
            {"audio": {"url": "https://example.com/audio.mp3"}},
            {"characters": [{"text": "A", "start": 0, "end": 0.3}]},
        ]
        with (
            patch.object(providers, "fal_request", side_effect=replies) as send,
            patch.object(httpx, "get", return_value=httpx.Response(200, content=b"a")),
        ):
            _, times = providers.fal_narrate("A", "voice", Path("scene"), lambda: None)
            self.assertEqual(times["characters"], ["A"])
            self.assertEqual(
                send.call_args.args[0], "fal-ai/elevenlabs/forced-alignment"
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

    def test_only_a_speech_denial_confirms_missing_speech_scope(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(tmp)
            queue.init(store)
            with store.connect() as db:
                db.execute(
                    "INSERT INTO productions VALUES ('a','film','personal story','warm','paused','scene one',?,1)",
                    (providers.LIMITED_ACCOUNT_CHECK,),
                )
            denial = httpx.Response(
                401, json={"detail": {"status": "missing_permissions"}}
            )
            with (
                patch.object(httpx, "post", return_value=denial) as send,
                patch.object(httpx, "get") as read,
            ):
                render.diagnose_paused_narration(store)
                render.diagnose_paused_narration(store)
                send.assert_called_once()
                self.assertEqual(send.call_args.kwargs["json"]["text"], "")
                self.assertNotIn("personal story", str(send.call_args))
                read.assert_not_called()
            with store.connect() as db:
                job = db.execute("SELECT state,error FROM productions").fetchone()
            self.assertEqual(job["state"], "paused")
            self.assertIn("allow Text to Speech", job["error"])

    def test_empty_input_rejection_is_inconclusive(self):
        with patch.object(httpx, "post", return_value=httpx.Response(422)):
            message = providers.check_speech_access("stock")
        self.assertIn("Resume production", message)
        self.assertNotIn("allow Text to Speech", message)
