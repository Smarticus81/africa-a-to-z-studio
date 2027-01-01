import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from studio.api import create_app
from studio.production import render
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

    def test_worker_claims_production_and_delivers_both_cuts(self):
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
            self.client.post(
                url, json={"text": "Generate both", "version": 1, "intent": "generate"}
            )

        def cut(folder, brief, voice, short, tick):
            tick("Encoding")
            name = "short" if short else "episode"
            (folder / f"{name}.mp4").touch()
            (folder / f"{name}.vtt").touch()

        # Stop the worker at its first idle poll after it has finished the queued job.
        with (
            patch.object(render, "assemble", side_effect=cut),
            patch.object(render, "archive") as archive,
            patch.object(render.time, "sleep", side_effect=StopIteration),
            self.assertRaises(StopIteration),
        ):
            render.work(self.store)
        archive.assert_called_once()
        job = self.client.get(f"/api/films/{film['id']}").json()["runs"][0]
        self.assertEqual(job["state"], "ready")
        self.assertCountEqual(
            job["outputs"], ["short.mp4", "short.vtt", "episode.mp4", "episode.vtt"]
        )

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
        def audio_pass(cut, brief, short, voice, progress):
            work = cut / "edit-0"
            work.mkdir()
            count, seconds = (1, 18) if short else (8, 46)
            for n in range(1, count + 1):
                shot = work / f"shot-{n:02}"
                shot.mkdir()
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

        def asset(model, payload, path, kind, tick):
            if path.exists():
                return
            if kind == "image":
                path.write_bytes(b"provider-fixture")
                return
            self.assertIn("audio_url", payload)
            length = render.duration(path.parent / "paced.mp3")
            render.ffmpeg(
                [
                    "-f",
                    "lavfi",
                    "-i",
                    "color=c=navy:s=128x72:r=24",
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
            patch.object(render, "shots_with_audio", side_effect=audio_pass),
            patch.object(render, "fal_asset", side_effect=asset),
        ):
            for short in (True, False):
                render.assemble(folder, "Script", "voice", short, lambda _: None)
                name = "short" if short else "episode"
                self.assertTrue((folder / (name + ".mp4")).exists())
                self.assertIn("Hello.", (folder / (name + ".vtt")).read_text())
