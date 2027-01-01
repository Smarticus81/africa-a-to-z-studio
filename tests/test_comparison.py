import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from studio.production import comparison as ab


class MatchedModels(unittest.TestCase):
    def setUp(self):
        self.script = "Intro\n1. HELLO (0:00 to 0:20)\nOn screen: A greeting.\nHost: Welcome to the studio. Here we mix pigments. Try it yourself!\n2. TOUR (0:20 to 0:50)\nHost: Upstairs!"
        self.direction = ab.Direction(
            presenter="An illustrator in blue.",
            setting="Sunny workshop.",
            art_direction="Textured 3D.",
            scenes=[
                ab.Beat(narration=n, visual="Single portrait.", motion="Waves a hand.")
                for n in (
                    "Welcome to the studio.",
                    "Here we mix pigments.",
                    "Try it yourself!",
                )
            ],
        )

    def test_script_guides_the_scene_and_allows_paraphrase(self):
        with patch.object(ab, "editor", return_value=self.direction):
            plan = ab.plan_scene(self.script)
            self.assertEqual(len(plan["scenes"]), 3)
            self.assertNotIn("Upstairs", ab.first_scene(self.script))
            self.direction.scenes[0].narration = "Welcome!"
            self.assertEqual(
                ab.plan_scene(self.script)["scenes"][0]["narration"], "Welcome!"
            )

    def test_sync_failure_never_publishes_a_raw_take(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)

            def fail(model, *_):
                if model == ab.SYNC_VIDEO:
                    raise ab.ProductionError("Sync failed")
                return "https://example.org/raw"

            with (
                patch.object(ab, "editor", return_value=self.direction),
                patch.object(ab, "prepare_art"),
                patch.object(ab, "bind_sync"),
                patch.object(ab, "common_voice", return_value=[200] * 3),
                patch.object(ab, "duration", return_value=200 / 30),
                patch.object(ab, "media_uri", return_value="data:fixture"),
                patch.object(ab, "fal_result", side_effect=fail),
                patch.object(ab, "finish") as finish,
                self.assertRaisesRegex(ab.ProductionError, "Sync failed"),
            ):
                ab.compare(folder, self.script, "voice", lambda _: None)
            finish.assert_not_called()
            self.assertFalse((folder / "comparison.mp4").exists())

    def test_cached_sync_must_match_exact_recording(self):
        with tempfile.TemporaryDirectory() as tmp:
            clip = Path(tmp) / "veo.sync.mp4"
            still, audio = Path(tmp) / "art.jpg", Path(tmp) / "voice.wav"
            still.write_bytes(b"portrait")
            audio.write_bytes(b"first")
            ab.bind_sync(clip, still, audio)
            audio.write_bytes(b"other")
            with self.assertRaisesRegex(ab.ProductionError, "recording changed"):
                ab.bind_sync(clip, still, audio)

    def test_matching_inputs_real_exports_and_resume(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            audio = folder / "voice.mp3"
            clip = folder / "mock.mp4"
            ab.ffmpeg(
                ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono", "-t", "6", audio]
            )
            ab.ffmpeg(
                [
                    "-f",
                    "lavfi",
                    "-i",
                    "color=c=navy:s=144x256:r=24",
                    "-t",
                    "6.667",
                    "-threads",
                    "1",
                    clip,
                ]
            )

            def art(work, *args):
                for n in range(1, 4):
                    d = work / f"shot-{n:02}"
                    d.mkdir(exist_ok=True)
                    (d / "art.jpg").write_bytes(bytes([n]))
                    if n == 2:
                        ab.save_json(d / "coverage.json", {"angle": "closer"})

            calls = {}
            sync = {}

            def capture(model, payload, receipt, *args):
                if model == ab.SYNC_VIDEO:
                    sync[(receipt.parent.name, receipt.name)] = payload
                    return "https://example.org/synced"
                calls[(model, receipt.parent.name)] = payload
                return "https://example.org/local"

            with (
                patch.object(ab, "editor", return_value=self.direction),
                patch.object(ab, "prepare_art", side_effect=art),
                patch.object(
                    ab, "record_scene", return_value=(audio.read_bytes(), {})
                ) as tts,
                patch.object(ab, "fal_result", side_effect=capture) as submit,
                patch.object(
                    ab,
                    "download_media",
                    side_effect=lambda url, out: out.hardlink_to(clip),
                ),
            ):
                for _ in range(2):
                    ab.compare(folder, self.script, "voice", lambda _: None)
                self.assertEqual(submit.call_count, 12)
                self.assertEqual(len(sync), 6)
                self.assertEqual(tts.call_count, 3)
                for i in range(1, 4):
                    omni, veo = [
                        calls[(engine, f"shot-{i:02}")] for engine in ab.MODELS.values()
                    ]
                    shot = f"shot-{i:02}"
                    for key in ab.MODELS:
                        args = sync[(shot, f"{key}.sync.receipt.json")]
                        self.assertEqual(args["video_url"], "https://example.org/local")
                        self.assertEqual(
                            args["audio_url"],
                            ab.media_uri(
                                folder / "test" / "edit-0" / shot / "voice.wav",
                                "audio/wav",
                            ),
                        )
                        self.assertEqual(args["sync_mode"], "cut_off")
                    self.assertEqual(omni["image_url"], veo["image_url"])
                    self.assertEqual(omni["prompt"], veo["prompt"])
                    self.assertEqual(omni["duration"], 8)
                    self.assertEqual(veo["duration"], "8s")
                    self.assertFalse(veo["generate_audio"])
                for name in ab.FILES:
                    self.assertAlmostEqual(ab.duration(folder / name), 20, delta=0.12)
