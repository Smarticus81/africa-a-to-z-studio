import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from studio.api import create_app
from studio.production import providers, queue, render
from studio.production.providers import ChatAction, FilmPlan, Scene
from studio.store import Store


class ConversationTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = Store(self.temp.name)
        self.client = TestClient(create_app(self.store))
        self.env = patch.dict(
            os.environ,
            {
                "OPENAI_API_KEY": "",
                "MIDJOURNEY_MCP_URL": "https://mcp.example/mcp",
                "FAL_KEY": "",
                "ELEVENLABS_API_KEY": "",
                "STUDIO_PASSWORD": "",
                "STUDIO_REQUIRE_LOGIN": "0",
            },
        )
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.client.close()
        self.temp.cleanup()

    def test_setup_and_auth_protect_legacy_and_production(self):
        with patch.dict(
            os.environ,
            {"STUDIO_REQUIRE_LOGIN": "1", "STUDIO_PASSWORD": "test-passphrase"},
        ):
            for path in ["/api/films", "/api/episodes"]:
                self.assertEqual(self.client.get(path).status_code, 401)
            self.assertEqual(
                self.client.post("/api/productions/test/approve").status_code, 401
            )
            self.assertEqual(
                self.client.post("/api/login", json={"password": "bad"}).status_code,
                401,
            )
            self.assertEqual(
                self.client.post(
                    "/api/login", json={"password": "test-passphrase"}
                ).status_code,
                200,
            )
            self.assertEqual(self.client.get("/api/films").status_code, 200)
            self.assertEqual(
                self.client.post(
                    "/api/films", headers={"origin": "https://other.example"}
                ).status_code,
                403,
            )

    def test_script_to_generation_with_missing_keys_and_retry(self):
        film = self.client.post("/api/films").json()
        url = f"/api/films/{film['id']}/messages"

        def send(text, intent, version):
            return self.client.post(
                url,
                json={
                    "text": text,
                    "intent": intent,
                    "voice": "warm",
                    "version": version,
                },
            )

        self.assertEqual(
            send("A pilot about two greetings.", "chat", 0).json()["version"], 1
        )
        result = send("Generate", "generate", 1).json()
        self.assertEqual(result["runs"], [])
        self.assertIn("Connect", result["messages"][-1]["text"])
        self.assertEqual(send("late edit", "script", 1).status_code, 409)
        with patch.dict(
            os.environ,
            {
                "OPENAI_API_KEY": "fixture",
                "ELEVENLABS_API_KEY": "fixture",
                "FAL_KEY": "fixture",
            },
        ):
            result = send("Generate both", "generate", 2).json()
            self.assertEqual(result["runs"][0]["state"], "queued")
            self.assertEqual(len(send("Again", "generate", 3).json()["runs"]), 1)

    def test_chat_selects_narrator_and_controls_render(self):
        film = self.client.post("/api/films").json()
        url = f"/api/films/{film['id']}/messages"
        version = 0

        def send(text, intent="chat", voice="warm"):
            nonlocal version
            response = self.client.post(
                url,
                json={
                    "text": text,
                    "intent": intent,
                    "voice": voice,
                    "version": version,
                },
            )
            self.assertEqual(response.status_code, 200)
            version = response.json()["version"]
            return response.json()

        send("An episode about traditional instruments.", "script", "default")
        decisions = [
            ChatAction(
                action="answer",
                reply="I selected Warm storyteller.",
                brief="",
                voice="warm",
            ),
            ChatAction(action="pause", reply="Pause", brief=""),
            ChatAction(action="resume", reply="Resume", brief=""),
        ]
        with (
            patch.dict(
                os.environ,
                {
                    "OPENAI_API_KEY": "fixture",
                    "ELEVENLABS_API_KEY": "fixture",
                    "FAL_KEY": "fixture",
                },
            ),
            patch("studio.production.api.editor", side_effect=decisions),
        ):
            self.assertEqual(
                send("Use the warm storyteller.", voice="default")["voice"], "warm"
            )
            self.assertEqual(
                send("Generate both", "generate")["runs"][0]["state"], "queued"
            )
            self.assertEqual(send("Hold the production.")["runs"][0]["state"], "paused")
            self.assertEqual(send("Continue.")["runs"][0]["state"], "queued")

    def test_clone_requires_consent(self):
        res = self.client.post(
            "/api/voices/enroll",
            data={"name": "Test", "consent": "false"},
            files={"file": ("x.wav", b"x")},
        )
        self.assertEqual(res.status_code, 422)

    def test_only_african_narrators_and_confirmed_verified_clones(self):
        catalog = self.client.get("/api/films").json()["voices"]
        self.assertEqual(len(catalog), 3)
        self.assertTrue(all("African" in v["name"] and v["confirmed"] for v in catalog))
        with patch.dict(os.environ, {"STUDIO_DEFAULT_VOICE_ID": "other"}):
            self.assertEqual(
                queue.voice_id(self.store, "default"), "3CXhjuOwoUO854fMNdkd"
            )
        res = self.client.post(
            "/api/voices/enroll",
            data={"name": "Test", "consent": "true"},
            files={"file": ("x.wav", b"x")},
        )
        self.assertEqual(res.status_code, 422)
        self.assertIn("accent", res.json()["detail"])
        with self.store.connect() as db:
            db.execute(
                "INSERT INTO narrators VALUES ('old','Older clone','provider-id',1,0)"
            )
        with self.assertRaises(providers.ProductionError):
            queue.voice_id(self.store, "old")
        url = "/api/voices/old/confirm-accent"
        self.assertEqual(
            self.client.post(url, json={"african_accent": False}).status_code, 422
        )
        self.assertEqual(
            self.client.post(url, json={"african_accent": True}).status_code, 200
        )
        self.assertEqual(queue.voice_id(self.store, "old"), "provider-id")
        with self.store.connect() as db:
            db.execute("UPDATE narrators SET verification=1 WHERE id='old'")
        with self.assertRaises(providers.ProductionError):
            queue.voice_id(self.store, "old")

    def test_legacy_auto_render_never_restarts(self):
        with self.store.connect() as db:
            db.execute(
                "INSERT INTO productions VALUES ('old','film','script','warm','working','rendering',NULL,1)"
            )
        queue.init(self.store)
        with self.store.connect() as db:
            self.assertEqual(
                db.execute("SELECT state FROM productions").fetchone()[0], "archived"
            )
            self.assertIn("Only a paused", queue.change_run(db, "film", "resume"))

    def start_preview(self):
        film = self.client.post("/api/films").json()
        url = f"/api/films/{film['id']}/messages"
        self.client.post(
            url, json={"text": "The episode script", "version": 0, "intent": "script"}
        )
        with patch.dict(
            os.environ,
            {
                "OPENAI_API_KEY": "fixture",
                "ELEVENLABS_API_KEY": "fixture",
                "FAL_KEY": "fixture",
            },
        ):
            result = self.client.post(
                url, json={"text": "Generate both", "version": 1, "intent": "generate"}
            )
        return f"/api/films/{film['id']}", result.json()["runs"][0]["id"]

    def poll_worker(self):
        # Only stop the worker's idle loop. subprocess also uses time.sleep
        # while waiting for ffmpeg and ffprobe to finish.
        with (
            patch.object(render, "time") as clock,
            self.assertRaises(StopIteration),
        ):
            clock.sleep.side_effect = StopIteration
            render.work(self.store)

    @staticmethod
    def cut(folder, brief, voice, short, tick, source):
        tick("Encoding")
        name = "short" if short else "episode"
        (folder / f"{name}.mp4").write_bytes(name.encode())
        (folder / f"{name}.vtt").touch()
        if short:
            (folder / "preview-plan.json").write_text("{}")
            (folder / "presenter.jpg").write_bytes(b"reference")

    def test_worker_only_delivers_full_episode_after_explicit_approval(self):
        film, job_id = self.start_preview()
        control = "/api/productions/" + job_id
        approve = control + "/approve"
        bad = {"preview_sha256": "0" * 64}
        self.assertEqual(self.client.post(approve, json=bad).status_code, 422)
        with (
            patch.object(render, "assemble", side_effect=self.cut) as cut,
            patch.object(render, "archive") as archive,
        ):
            self.poll_worker()
            job = self.client.get(film).json()["runs"][0]
            self.assertEqual(job["state"], "awaiting_approval")
            self.assertIsNone(job["approved_at"])
            self.assertCountEqual(job["outputs"], ["short.mp4", "short.vtt"])
            self.assertEqual(self.client.post(approve, json=bad).status_code, 422)
            self.client.post(control + "/resume")
            self.client.post(control + "/pause")
            with patch("studio.production.api.missing_services", return_value=[]):
                chat = self.client.post(
                    film + "/messages",
                    json={"text": "generate the full episode", "version": 2},
                )
                self.assertEqual(len(chat.json()["runs"]), 1)
            self.poll_worker()
            cut.assert_called_once()
            self.assertTrue(cut.call_args.args[3])
            payload = {"preview_sha256": job["preview_sha256"]}
            for _ in range(2):
                self.assertEqual(
                    self.client.post(approve, json=payload).status_code, 200
                )
            self.client.post(control + "/pause")
            self.poll_worker()
            cut.assert_called_once()
            self.client.post(control + "/resume")
            self.poll_worker()
            self.client.post(approve, json=payload)
            self.poll_worker()
            self.assertEqual(
                [call.args[3] for call in cut.call_args_list], [True, False]
            )
            self.assertEqual(
                [call.args[2] for call in archive.call_args_list], [True, False]
            )
            self.assertEqual(
                cut.call_args_list[0].args[2], cut.call_args_list[1].args[2]
            )
        job = self.client.get(film).json()["runs"][0]
        self.assertEqual(job["state"], "ready")
        self.assertIsNotNone(job["approved_at"])
        self.assertCountEqual(
            job["outputs"], ["short.mp4", "short.vtt", "episode.mp4", "episode.vtt"]
        )

    def test_explicit_nano_banana_option_and_private_scenes(self):
        film = self.client.post("/api/films").json()
        path = f"/api/films/{film['id']}"
        url = path + "/messages"
        self.client.post(
            url,
            json={"text": "A story about a river.", "intent": "script", "version": 0},
        )
        with patch.dict(
            os.environ,
            {
                "OPENAI_API_KEY": "fixture",
                "FAL_KEY": "fixture",
                "ELEVENLABS_API_KEY": "fixture",
                "MIDJOURNEY_MCP_URL": "",
            },
        ):
            data = {"text": "Generate", "intent": "generate", "version": 1}
            pending = self.client.post(url, json=data).json()
            self.assertEqual(pending["runs"], [])
            self.assertIn("Midjourney", pending["messages"][-1]["text"])
            job = self.client.post(
                url, json={**data, "version": 2, "art_source": "fal"}
            ).json()["runs"][0]
        self.assertEqual(job["art_source"], "fal")
        short = self.store.directory / "productions" / job["id"] / "short"
        shot = short / "edit-0" / "shot-01"
        shot.mkdir(parents=True)
        providers.save_json(short / "active.json", {"edit": "edit-0", "count": 1})
        root = "/api/productions/" + job["id"] + "/scenes/"
        (shot / "take-1.image").write_bytes(b"unchecked")
        for suffix in (
            "1/take-1.image",
            "0/art.jpg",
            "2/art.jpg",
            "1/art.jpg",
            "1/segment.mp4",
        ):
            self.assertEqual(self.client.get(root + suffix).status_code, 404)
        (shot / "art.jpg").write_bytes(b"accepted")
        self.assertEqual(self.client.get(root + "1/art.jpg").content, b"accepted")
        self.assertEqual(
            self.client.get(path).json()["runs"][0]["scenes"][0]["status"], "passed"
        )
        (shot / "segment.mp4").write_bytes(b"scene")
        self.assertEqual(self.client.get(root + "1/segment.mp4").content, b"scene")
        self.assertEqual(
            self.client.get(path).json()["runs"][0]["scenes"][0]["status"], "ready"
        )
        with patch.dict(
            os.environ, {"STUDIO_REQUIRE_LOGIN": "1", "STUDIO_PASSWORD": "fixture"}
        ):
            self.assertEqual(self.client.get(root + "1/segment.mp4").status_code, 401)
            self.assertEqual(self.client.get(root + "1/art.jpg").status_code, 401)

    def test_comparison_cannot_replace_or_approve_existing_preview(self):
        film, original = self.start_preview()
        with (
            patch.object(render, "assemble", side_effect=self.cut),
            patch.object(render, "archive"),
        ):
            self.poll_worker()
        with patch(
            "studio.production.api.missing_services", return_value=["Midjourney"]
        ):
            result = self.client.post(
                film + "/messages",
                json={
                    "text": "Compare",
                    "intent": "compare",
                    "version": 2,
                    "voice": "warm",
                },
            ).json()
        run, prior = result["runs"]
        self.assertTrue(run["comparison"])
        self.assertEqual(prior["id"], original)
        self.assertEqual(prior["state"], "awaiting_approval")

        def simulate(folder, brief, voice, tick):
            for name in ["comparison.mp4", "veo.mp4", "omni.mp4"]:
                (folder / name).write_bytes(b"test")

        with (
            patch(
                "studio.production.comparison.compare", side_effect=simulate
            ) as compare,
            patch.object(render, "assemble") as normal,
        ):
            self.poll_worker()
            compare.assert_called_once()
            normal.assert_not_called()
        job = self.client.get(film).json()["runs"][0]
        self.assertEqual(job["state"], "ready")
        self.assertEqual(len(job["outputs"]), 3)
        root = "/api/productions/" + run["id"]
        self.assertEqual(
            self.client.get(root + "/files/comparison.mp4").content, b"test"
        )
        self.assertEqual(
            self.client.post(
                root + "/approve", json={"preview_sha256": prior["preview_sha256"]}
            ).status_code,
            422,
        )

    def test_worker_private_opening_and_first_line_isolated_from_approval(self):
        from test_visual import sample

        film, preview = self.start_preview()
        with (
            patch.object(render, "assemble", side_effect=self.cut),
            patch.object(render, "archive"),
        ):
            self.poll_worker()
        before = self.client.get(film).json()["runs"][0]
        endpoint = film + "/opening"

        def upload(image):
            return self.client.post(
                endpoint + "?version=2",
                files={"file": ("test.jpg", image, "image/jpeg")},
            )

        self.assertEqual(upload(sample(split=True)).status_code, 422)
        self.assertEqual(upload(b"not an image").status_code, 422)
        saved = upload(sample()).json()
        self.assertTrue(saved["opening"])
        self.assertFalse(saved["runs"][0]["current"])
        self.assertEqual(upload(sample()).status_code, 422)
        with patch.dict(os.environ, {"STUDIO_PASSWORD": "private"}):
            self.assertEqual(self.client.get(endpoint).status_code, 401)
        image = self.client.get(endpoint).content
        self.assertEqual(
            self.client.post(
                "/api/productions/" + preview + "/approve",
                json={"preview_sha256": before["preview_sha256"]},
            ).status_code,
            422,
        )
        with patch("studio.production.api.missing_services", return_value=[]):
            state = self.client.post(
                film + "/messages",
                json={"text": "Compare", "intent": "compare", "version": 3},
            ).json()

        def comparison(folder, *_):
            self.assertEqual((folder / "opening.jpg").read_bytes(), image)
            audio = queue.first_recording(folder.parent, folder.name)
            audio.parent.mkdir(parents=True)
            render.ffmpeg(
                [
                    "-f",
                    "lavfi",
                    "-i",
                    "sine=frequency=200:sample_rate=48000",
                    "-t",
                    "2",
                    audio,
                ]
            )

        with patch("studio.production.comparison.compare", side_effect=comparison):
            self.poll_worker()
        control = {
            "text": "One line",
            "intent": "test-line",
            "version": 4,
            "recording": state["runs"][0]["id"],
        }
        with patch.dict(os.environ, {"FAL_KEY": "fixture"}):
            self.assertEqual(
                self.client.post(
                    film + "/messages", json={**control, "voice": "warm"}
                ).status_code,
                422,
            )
            job = self.client.post(film + "/messages", json=control).json()["runs"][0]
            self.assertTrue(job["line_test"])
            self.assertEqual(
                self.client.post(film + "/messages", json=control).status_code, 409
            )

        def movie(url, path):
            render.ffmpeg(
                [
                    "-f",
                    "lavfi",
                    "-i",
                    "testsrc2=s=180x320:r=24",
                    "-threads",
                    "1",
                    "-t",
                    "2",
                    path,
                ]
            )

        with (
            patch.object(
                render, "fal_result", return_value="https://example.org/video"
            ) as submit,
            patch.object(render, "download_media", side_effect=movie),
            patch.object(render, "assemble") as full,
            patch.object(render, "record_scene") as tts,
        ):
            self.poll_worker()
            full.assert_not_called()
            tts.assert_not_called()
            run = self.client.get(film).json()["runs"][0]
            self.assertEqual(run["state"], "ready", run["error"])
            submit.assert_called_once()
            self.assertEqual(submit.call_args.args[0], providers.SYNC_PORTRAIT)
            self.assertEqual(set(submit.call_args.args[1]), {"image_url", "audio_url"})
        self.assertEqual(run["outputs"], ["lip-test.mp4"])
        uri = "/api/productions/" + job["id"]
        self.assertEqual(self.client.get(uri + "/files/lip-test.mp4").status_code, 200)
        self.assertEqual(
            self.client.post(
                uri + "/approve", json={"preview_sha256": before["preview_sha256"]}
            ).status_code,
            422,
        )
        self.assertEqual(self.client.delete(endpoint + "?version=5").status_code, 200)
        self.assertEqual(self.client.get(endpoint).status_code, 404)

    def test_worker_rejects_changed_preview_narrator_or_script(self):
        film, job_id = self.start_preview()
        with (
            patch.object(render, "assemble", side_effect=self.cut),
            patch.object(render, "archive"),
        ):
            self.poll_worker()
        job = self.client.get(film).json()["runs"][0]

        def approve():
            return self.client.post(
                "/api/productions/" + job_id + "/approve",
                json={"preview_sha256": job["preview_sha256"]},
            )

        path = self.store.directory / "productions" / job_id / "short.mp4"
        path.write_bytes(b"changed")
        self.assertEqual(approve().status_code, 422)
        path.write_bytes(b"short")
        for version, voice, text in [
            (2, "warm", "The episode script"),
            (3, "default", "New script"),
        ]:
            result = self.client.post(
                film + "/messages",
                json={
                    "version": version,
                    "intent": "script",
                    "text": text,
                    "voice": voice,
                },
            )
            self.assertFalse(result.json()["runs"][0]["current"])
            self.assertEqual(approve().status_code, 422)
        self.assertEqual(
            self.client.get(film).json()["runs"][0]["state"], "awaiting_approval"
        )

    def test_interpolates_once_per_video_and_resumes_download(self):
        import httpx

        output = Path(self.temp.name) / "performance.mp4"

        def result(model, payload, receipt, kind, tick):
            receipt.touch()
            return "https://example.com/" + model

        with (
            patch.object(providers, "fal_result", side_effect=result) as submit,
            patch.object(httpx, "stream") as download,
        ):
            download.return_value.__enter__.return_value = httpx.Response(
                200, content=b"clip"
            )

            def create():
                providers.fal_asset("avatar", {}, output, "video", lambda: None)

            create()
            create()
            self.assertEqual(submit.call_count, 2)
            model, request = submit.call_args.args[:2]
            self.assertEqual(model, "topaz/interpolate/video")
            self.assertEqual(request["target_fps"], 60)
            self.assertEqual(request["slowdown_factor"], 1)
            self.assertEqual(request["video_url"], "https://example.com/avatar")
            output.unlink()
            create()
            self.assertEqual(submit.call_count, 3)
            self.assertEqual(submit.call_args.args[0], model)

    def test_worker_cannot_approve_a_superseded_take(self):
        film, job_id = self.start_preview()
        with (
            patch.object(render, "assemble", side_effect=self.cut),
            patch.object(render, "archive"),
        ):
            self.poll_worker()
        job = self.client.get(film).json()["runs"][0]
        with patch("studio.production.api.missing_services", return_value=[]):
            response = self.client.post(
                film + "/messages",
                json={"version": 2, "intent": "generate", "text": "Another take"},
            )
        self.assertEqual(
            [row["state"] for row in response.json()["runs"]], ["queued", "superseded"]
        )
        approval = self.client.post(
            "/api/productions/" + job_id + "/approve",
            json={"preview_sha256": job["preview_sha256"]},
        )
        self.assertEqual(approval.status_code, 422)

    def test_worker_carries_approved_presenter_into_full_script(self):
        root = Path(self.temp.name)
        approved = {"presenter": "Character approved in the preview", "scenes": []}
        providers.save_json(root / "preview-plan.json", approved)
        plan = FilmPlan(
            title="Test",
            presenter="Different presenter",
            scenes=[Scene(narration="Hello.", visual="A city.", framing="cutaway")]
            * 40,
        )
        cut = root / "episode"
        cut.mkdir()
        with (
            patch.object(render, "plan_cut", return_value=plan) as direct,
            patch.object(render, "narrate", return_value=(b"voice", {})),
            patch.object(render, "duration", return_value=10),
        ):
            _, script, _, _ = render.shots_with_audio(
                cut, "story", False, "voice", lambda _: None
            )
        direct.assert_called_once_with("story", False, None, approved)
        self.assertEqual(script["presenter"], approved["presenter"])
        self.assertEqual(script["scenes"][0]["framing"], "presenter")

    def test_worker_checks_smooth_motion_and_sync(self):
        source = Path(self.temp.name) / "motion.mp4"
        render.ffmpeg(
            [
                "-f",
                "lavfi",
                "-i",
                "testsrc2=size=320x320:rate=60",
                "-t",
                "1",
                "-threads",
                "1",
                source,
            ]
        )
        image = render.continuation_frame(source)
        self.assertEqual(render.probe(image)["streams"][0]["width"], 320)
        video = {
            "codec_type": "video",
            "width": 1920,
            "height": 1080,
            "duration": "400.833268",
            "avg_frame_rate": "369408000/6156799",
        }
        audio = {"codec_type": "audio", "duration": "400.859292"}
        info = {"streams": [video, audio], "format": {"duration": "400.86"}}
        with (
            patch.object(render, "probe", return_value=info),
            patch.object(render, "ffmpeg"),
        ):
            render.validated_cut("episode.mp4", False)
            video["avg_frame_rate"] = "30/1"
            with self.assertRaisesRegex(providers.ProductionError, "profile"):
                render.validated_cut("episode.mp4", False)
            video["avg_frame_rate"] = "60/1"
            audio["duration"] = "401.0"
            with self.assertRaisesRegex(providers.ProductionError, "durations"):
                render.validated_cut("episode.mp4", False)

    def test_actual_vertical_and_wide_media_with_fixture_providers(self):
        from studio.production.providers import save_json

        folder = Path(self.temp.name) / "media"
        folder.mkdir()
        scene = Scene(
            narration="Hello and welcome.",
            visual="A presenter at a work table.",
            framing="presenter",
        )

        # Verify the delivery lengths with real FFmpeg; smaller fixture frames are upscaled by the real delivery encoder.
        def audio_pass(cut, brief, short, voice, progress, prepare):
            work = cut / "edit-0"
            work.mkdir()
            count, seconds = (1, 18) if short else (8, 46)
            for n in range(1, count + 1):
                shot = work / f"shot-{n:02}"
                shot.mkdir()
                (shot / "art.jpg").write_bytes(b"fixture")
                render.ffmpeg(
                    [
                        "-f",
                        "lavfi",
                        "-i",
                        "anullsrc=r=48000:cl=mono",
                        "-t",
                        str(seconds),
                        shot / "speech.mp3",
                    ]
                )
                save_json(
                    shot / "timing.json",
                    {
                        "characters": list("Hello."),
                        "character_start_times_seconds": [0, 0.1, 0.2, 0.3, 0.4, 0.5],
                        "character_end_times_seconds": [0.1, 0.2, 0.3, 0.4, 0.5, 0.6],
                    },
                )
            return (
                work,
                FilmPlan(
                    title="Test",
                    presenter="A fictional illustrator.",
                    scenes=[scene] * count,
                ).model_dump(),
                [seconds] * count,
                1.0,
            )

        def asset(model, payload, path, kind, tick, **kwargs):
            if path.exists():
                return
            if kind == "image":
                path.write_bytes(b"provider-fixture")
                return
            self.assertIn("audio_url", payload)
            length = render.duration(path.parent / "paced.wav")
            render.ffmpeg(
                [
                    "-f",
                    "lavfi",
                    "-i",
                    "color=c=navy:s=128x72:r=60",
                    "-t",
                    str(length),
                    "-c:v",
                    "libx264",
                    "-preset",
                    "ultrafast",
                    path,
                ]
            )

        with (
            patch.object(render, "preview_refs"),
            patch.object(render, "save_references"),
            patch.object(render, "shots_with_audio", side_effect=audio_pass),
            patch.object(render, "fal_asset", side_effect=asset),
        ):
            for short in (True, False):
                render.assemble(folder, "Script", "voice", short, lambda _: None)
                name = "short" if short else "episode"
                self.assertTrue((folder / (name + ".mp4")).exists())
                self.assertIn("Hello.", (folder / (name + ".vtt")).read_text())
