"""No live fal requests or application secrets."""

import base64
import os
import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import MagicMock, patch

import httpx

from studio.production import providers, queue, render, sync_media
from studio.production.sync_errors import LEGACY_LINK_ERROR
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
        self.assertEqual(providers.json_file(receipt)["result"], self.result)
        self.assertEqual(providers.json_file(receipt)["rejection"]["reason"], "face")
        with store.connect() as db:
            state, error = db.execute(
                "SELECT state,error FROM productions WHERE id='line'"
            ).fetchone()
        self.assertEqual(state, "sync_review")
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
            [r.parent.name for r in queue.unfinished_sync_receipts(self.root)],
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

    def test_legacy_failure_requires_explicit_retry_and_keeps_other_work(self):
        store = Store(self.root)
        queue.init(store)
        with store.connect() as db:
            db.execute(
                "INSERT INTO films(id,brief,voice,created) VALUES('film','story','warm',0)"
            )
            db.execute(
                "INSERT INTO productions VALUES ('job','film','story','warm','paused','test',?,2)",
                (LEGACY_LINK_ERROR,),
            )
            db.execute(
                "INSERT INTO production_reviews(job,provider_id) VALUES ('job',?)",
                (queue.NARRATORS["warm"][1],),
            )
            db.execute("INSERT INTO art_jobs VALUES ('job','fal')")
        shot = self.root / "productions" / "job" / "short" / "edit-0" / "shot-01"
        shot.mkdir(parents=True)
        receipt = shot / "performance.receipt.json"
        providers.save_json(receipt, self.urls)
        providers.save_json(shot / "speech.receipt.json", self.urls)
        other = shot.parent / "shot-02"
        other.mkdir()
        providers.save_json(other / "performance.receipt.json", self.urls)
        (other / "segment.mp4").write_bytes(b"done")
        (other / "performance.mp4").write_bytes(b"done")
        body = {
            "detail": [
                {
                    "loc": ["body", "image_url"],
                    "msg": "Data URLs are not supported, use HTTP accessible image and audio URLs.",
                }
            ]
        }
        with (
            patch.object(httpx, "post") as send,
            patch.object(
                httpx, "get", return_value=httpx.Response(422, json=body)
            ) as get,
            patch.object(sync_media, "check_storage"),
        ):
            render.diagnose_paused_sync(store)
            with store.connect() as db:
                self.assertIn("Retry lip sync", queue.change_run(db, "film", "resume"))
            with self.assertRaises(providers.SyncRejected):
                providers.fal_request(
                    providers.SYNC_PORTRAIT, {}, receipt, lambda: None
                )
            get.assert_called_once()
            self.assertTrue(receipt.exists())
            with store.connect() as db:
                db.execute("UPDATE films SET brief='edited'")
            with self.assertRaises(providers.ProductionError):
                queue.retry_sync(store, "job")
            self.assertTrue(receipt.exists())
            with store.connect() as db:
                db.execute("UPDATE films SET brief='story'")
            queue.retry_sync(store, "job")
            with self.assertRaises(providers.ProductionError):
                queue.retry_sync(store, "job")
            send.assert_not_called()
        self.assertFalse(receipt.exists())
        self.assertEqual(len(list(shot.glob("*.rejected-*.json"))), 1)
        self.assertEqual(providers.json_file(shot / "speech.receipt.json"), self.urls)
        self.assertEqual(
            providers.json_file(other / "performance.receipt.json"), self.urls
        )
        self.assertEqual((other / "segment.mp4").read_bytes(), b"done")
        run = queue.state(store, "film")["runs"][0]
        self.assertEqual(run["state"], "queued")
        self.assertIsNone(run["approved_at"])
        with self.assertRaises(providers.ProductionError):
            queue.approve(store, "job", "a" * 64)

    def test_signed_inputs_are_checked_released_and_never_resubmitted(self):
        payload = {
            "image_url": "data:image/jpeg;base64,"
            + base64.b64encode(b"picture").decode(),
            "audio_url": "data:audio/wav;base64,"
            + base64.b64encode(b"recording").decode(),
        }
        receipt = self.root / "line.receipt.json"
        client = MagicMock()
        client.generate_presigned_url.side_effect = lambda op, **kw: (
            "https://storage.example/" + kw["Params"]["Key"] + "?signature=private"
        )
        data = {"status_url": self.urls["status"], "response_url": self.result}
        responses = [
            httpx.Response(200, json={"status": "COMPLETED"}),
            httpx.Response(
                200, json={"video": {"url": "https://fal.example/done.mp4"}}
            ),
        ]
        with (
            patch.dict(os.environ, {"STUDIO_S3_BUCKET": "bucket"}),
            patch.object(sync_media, "storage_client", return_value=client),
            patch.object(
                httpx, "post", return_value=httpx.Response(200, json=data)
            ) as submit,
            patch.object(
                httpx,
                "stream",
                side_effect=[
                    nullcontext(httpx.Response(206, content=b"p")),
                    nullcontext(httpx.Response(206, content=b"r")),
                ],
            ) as check,
            patch.object(
                httpx,
                "get",
                side_effect=[httpx.ReadTimeout("interrupted"), *responses, *responses],
            ),
        ):
            with self.assertRaises(httpx.ReadTimeout):
                providers.fal_request(
                    providers.SYNC_PORTRAIT, payload, receipt, lambda: None
                )
            client.delete_object.assert_not_called()
            self.assertNotIn("signature", receipt.read_text())
            for _ in range(2):
                providers.fal_request(
                    providers.SYNC_PORTRAIT, payload, receipt, lambda: None
                )
        self.assertEqual(client.put_object.call_count, 2)
        self.assertEqual(
            [c.kwargs["Body"] for c in client.put_object.call_args_list],
            [b"picture", b"recording"],
        )
        self.assertEqual(check.call_count, 2)
        self.assertEqual(client.delete_object.call_count, 2)
        self.assertEqual(submit.call_count, 1)
        sent = submit.call_args.kwargs["json"]
        self.assertTrue(sent["image_url"].startswith("https://storage.example/"))
        self.assertIn(".wav?", sent["audio_url"])
        self.assertNotIn("data:", str(sent))
        self.assertEqual(providers.json_file(receipt), self.urls)
        for call in client.generate_presigned_url.call_args_list:
            self.assertEqual(call.args[0], "get_object")
            self.assertLessEqual(call.kwargs["ExpiresIn"], 7200)

    def test_failed_link_check_stops_before_spending(self):
        receipt = self.root / "line.receipt.json"
        client = MagicMock()
        client.generate_presigned_url.return_value = (
            "https://storage.example/file.wav?signature=private"
        )
        with (
            patch.dict(os.environ, {"STUDIO_S3_BUCKET": "bucket"}),
            patch.object(sync_media, "storage_client", return_value=client),
            patch.object(httpx, "post") as submit,
            patch.object(
                httpx, "stream", return_value=nullcontext(httpx.Response(403))
            ),
            self.assertRaisesRegex(
                providers.ProductionError, "private storage"
            ) as caught,
        ):
            providers.fal_request(
                providers.SYNC_VIDEO,
                {
                    "video_url": "https://fal.example/src.mp4",
                    "audio_url": "data:audio/wav;base64,YQ==",
                },
                receipt,
                lambda: None,
            )
        self.assertNotIn("signature", str(caught.exception))
        submit.assert_not_called()
        client.delete_object.assert_called_once()
        self.assertFalse(receipt.with_suffix(".sending").exists())
        self.assertFalse(receipt.exists())
