"""No live fal requests or application secrets."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

from studio.production import providers, queue, render
from studio.store import Store


class SyncTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        env = patch.dict(os.environ, {"FAL_KEY": "test-key"})
        env.start()
        self.addCleanup(env.stop)
        self.result = "https://queue.fal.run/fal-ai/sync-lipsync/requests/fixture"
        self.urls = {"result": self.result, "status": self.result + "/status"}

    def test_paused_result_diagnosis_only_reads_once(self):
        store = Store(self.root)
        queue.init(store)
        with store.connect() as db:
            db.execute("INSERT INTO films(id,created) VALUES('film',0)")
            db.execute(
                "INSERT INTO productions VALUES ('source','film','story','warm','ready','done',NULL,1)"
            )
            db.execute("INSERT INTO scene_comparisons VALUES ('source')")
            db.execute(
                "INSERT INTO productions VALUES ('line','film','story','warm','paused','test',?,2)",
                (providers.LEGACY_SYNC_ERROR,),
            )
            db.execute("INSERT INTO line_tests VALUES ('line','source')")
        receipt = self.root / "productions" / "line" / "line.receipt.json"
        receipt.parent.mkdir()
        providers.save_json(receipt, self.urls)
        body = {
            "detail": [
                {
                    "loc": ["body", "image_url"],
                    "msg": "No face detected https://private.invalid/secret private-text",
                    "input": "test-key",
                    "type": "value_error",
                }
            ]
        }
        with (
            patch.object(httpx, "post") as send,
            patch.object(
                httpx, "get", return_value=httpx.Response(422, json=body)
            ) as read,
            self.assertLogs("studio.production.sync_errors") as logs,
        ):
            render.diagnose_paused_sync(store)
            render.diagnose_paused_sync(store)
        send.assert_not_called()
        read.assert_called_once()
        self.assertEqual(read.call_args.args[0], self.result)
        self.assertEqual(providers.json_file(receipt), self.urls)
        with store.connect() as db:
            state, error = db.execute(
                "SELECT state,error FROM productions WHERE id='line'"
            ).fetchone()
        self.assertEqual(state, "paused")
        self.assertIn("face", error)
        for private in ("secret", "private", "test-key", "story"):
            self.assertNotIn(private, error + str(logs.output))

    def test_only_unfinished_portrait_receipts_are_checked(self):
        work = self.root / "short" / "edit-0"
        for n in range(1, 5):
            path = work / f"shot-{n:02}"
            path.mkdir(parents=True)
            providers.save_json(path / "performance.receipt.json", self.urls)
            providers.save_json(path / "speech.receipt.json", self.urls)
        (work / "shot-02" / "performance.mp4").touch()
        (work / "shot-03" / "performance.interpolation.json").touch()
        self.assertEqual(
            [r.parent.name for r in render.unfinished_sync_receipts(self.root)],
            ["shot-01", "shot-04"],
        )

    def test_no_requests_for_missing_or_invalid_receipts(self):
        receipt = self.root / "line.receipt.json"
        with patch.object(httpx, "get") as read, patch.object(httpx, "post") as submit:
            self.assertIsNone(providers.diagnose_sync_receipt(receipt))
            providers.save_json(receipt, {"result": "https://example.org/untrusted"})
            self.assertIsNone(providers.diagnose_sync_receipt(receipt))
            read.assert_not_called()
            submit.assert_not_called()

    def test_sync_errors_do_not_blame_credits(self):
        for body, expected in [
            (
                {
                    "detail": [
                        {"msg": "invalid resolution", "loc": ["body", "image_url"]}
                    ]
                },
                "dimensions",
            ),
            ({"detail": [{"type": "content_policy_violation"}]}, "safety"),
            ({"detail": "Audio could not be decoded"}, "audio"),
            ({"detail": "File download failed"}, "link"),
            ({"detail": "something private"}, "fal history"),
        ]:
            with self.assertRaisesRegex(providers.ProductionError, expected):
                providers.checked_fal(
                    httpx.Response(422, json=body), providers.SYNC_PORTRAIT, "result"
                )
