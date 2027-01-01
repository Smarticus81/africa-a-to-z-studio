"""Offline visual QA, cross-scene references and real MCP client protocol tests."""

import base64
import io
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from PIL import Image

from studio.production import art, midjourney, providers, render
from studio.production.providers import FilmPlan, ProductionError, Scene, save_json


def sample(split=False, wide=False):
    image = Image.linear_gradient("L").resize((540, 960)).convert("RGB")
    if split:
        image.paste("black", (0, 320, 540, 640))
    if wide:
        image = image.transpose(Image.Transpose.ROTATE_90)
    buf = io.BytesIO()
    image.save(buf, "JPEG")
    return buf.getvalue()


def idle(*args):
    pass


def passed(**overrides):
    fields = dict.fromkeys(art.Review.model_fields, True)
    fields.update(correction="")
    fields.update(overrides)
    return art.Review(**fields)


class VisualTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.work = self.root / "short" / "edit-0"
        self.work.mkdir(parents=True)
        self.plan = FilmPlan(
            title="Fixture",
            presenter="A potter with long braids.",
            characters={
                "lead": "A potter with long braids.",
                "helper": "An apprentice in green.",
            },
            locations={"studio": "North light, one wheel at the left."},
            art_direction="Ochre, iron red and charcoal with a teal accent.",
            scenes=[
                Scene(
                    narration="Clay.",
                    visual="A potter in profile at a table.",
                    framing="presenter",
                    cast=["lead"],
                    location="studio",
                    motion="Raises one hand.",
                ),
                Scene(
                    narration="Water.",
                    visual="An apprentice at the wheel.",
                    framing="cutaway",
                    cast=["helper"],
                    location="studio",
                    motion="Turns the wheel.",
                ),
                Scene(
                    narration="Earth.",
                    visual="Both at the wheel.",
                    framing="cutaway",
                    cast=["lead", "helper"],
                    location="studio",
                    motion="The clay rises.",
                ),
            ],
        )
        env = patch.dict(
            os.environ,
            {
                "MIDJOURNEY_MCP_URL": "https://mcp.example/mcp",
                "MIDJOURNEY_MCP_TOKEN": "fixture",
                "STUDIO_SCENE_CONCURRENCY": "4",
            },
        )
        env.start()
        self.addCleanup(env.stop)

    def test_local_checks(self):
        for split, wide, expected in (
            (True, False, "stacked"),
            (True, True, "side-by-side"),
            (False, False, ""),
        ):
            with Image.open(io.BytesIO(sample(split, wide))) as image:
                reason = art.panel_reason(image)
                if expected:
                    self.assertIn(expected, reason)
                else:
                    self.assertEqual(reason, "")
        bad = self.root / "blank.jpg"
        Image.new("RGB", (540, 960)).save(bad)
        self.assertIn("Blank", art.inspect_file(bad, "9:16")[0])
        self.assertIn("16:9", art.inspect_file(bad, "16:9")[0])

    def test_saved_frame_is_checked_and_never_silently_redrawn(self):
        pinned = sample()
        (self.root / "opening.jpg").write_bytes(pinned)
        plan = self.plan.model_dump()
        plan["scenes"] = plan["scenes"][:1]
        with (
            patch.object(art, "editor", return_value=passed()),
            patch.object(art, "draw") as draw,
        ):
            art.prepare_art(self.work, plan, True, "fal", idle, idle)
            draw.assert_not_called()
            self.assertEqual((self.root / "presenter.jpg").read_bytes(), pinned)
        work = self.root / "short" / "edit-1"
        work.mkdir()
        with (
            patch.object(
                art,
                "editor",
                return_value=passed(clear_speaking_face_if_required=False),
            ),
            patch.object(art, "draw") as draw,
        ):
            with self.assertRaisesRegex(ProductionError, "saved opening frame"):
                art.prepare_art(work, plan, True, "fal", idle, idle)
            draw.assert_not_called()

    def test_stacked_opening_stops_every_paid_downstream_stage_and_resume(self):
        def bad(prompt, ratio, path, ref, tick):
            self.assertNotIn("Raises one hand", prompt)
            path.write_bytes(sample(True))

        with (
            patch.object(render, "plan_cut", return_value=self.plan),
            patch.object(midjourney, "imagine", side_effect=bad) as draw,
            patch.object(art, "editor") as vision,
            patch.object(art, "fal_asset") as images,
            patch.object(render, "record_scene") as voice,
            patch.object(render, "fal_asset") as video,
        ):
            for _ in range(2):
                with self.assertRaisesRegex(ProductionError, "stacked panels"):
                    render.assemble(self.root, "story", "test", True, idle)
            self.assertEqual(draw.call_count, 2)
            self.assertIn("Correction", draw.call_args.args[0])
            for service in (vision, images, voice, video):
                service.assert_not_called()
            self.assertFalse((self.work / "shot-01" / "art.jpg").exists())

    def test_later_failure_stops_narration_and_video(self):
        def fake(source, prompt, ratio, path, references, tick):
            path.write_bytes(sample())

        with (
            patch.object(render, "plan_cut", return_value=self.plan),
            patch.object(art, "draw", side_effect=fake) as img,
            patch.object(
                art,
                "editor",
                side_effect=[
                    passed(),
                    passed(
                        consistent_character_and_setting=False,
                        correction="Restore braids",
                    ),
                    passed(single_composition=False, correction="Remove grid"),
                ],
            ),
            patch.object(render, "record_scene") as voice,
            patch.object(render, "fal_asset") as video,
            self.assertRaisesRegex(ProductionError, "scene 2.*Remove grid"),
        ):
            render.assemble(self.root, "story", "test", True, idle)
        self.assertEqual(img.call_count, 3)
        self.assertIn("Restore braids", img.call_args.args[1])
        voice.assert_not_called()
        video.assert_not_called()

    def test_only_repair_failed_scene_and_reuse_multi_character_references(self):
        def hero(prompt, ratio, path, reference, tick):
            path.write_bytes(sample())

        def nano(model, payload, path, kind, tick):
            self.assertEqual(model, "fal-ai/nano-banana-pro/edit")
            self.assertEqual(payload["resolution"], "2K")
            path.write_bytes(sample(wide=payload["aspect_ratio"] == "16:9"))

        plan = self.plan.model_dump()
        with (
            patch.object(midjourney, "imagine", side_effect=hero) as mj,
            patch.object(art, "fal_asset", side_effect=nano) as draw,
            patch.object(
                art,
                "editor",
                side_effect=[
                    passed(),
                    passed(clean_anatomy_and_no_text=False, correction="Remove text."),
                    passed(),
                    passed(),
                    passed(),
                    passed(),
                    passed(),
                ],
            ) as review,
        ):
            for _ in range(2):
                art.prepare_art(self.work, plan, True, "midjourney", idle, idle)
            mj.assert_called_once()
            self.assertEqual(draw.call_count, 3)
            self.assertEqual(review.call_count, 4)
            self.assertEqual(len(draw.call_args.args[1]["image_urls"]), 2)
            self.assertIn("apprentice in green", draw.call_args.args[1]["prompt"])
            self.assertEqual(len(review.call_args.kwargs["images"]), 3)
            save_json(self.root / "preview-plan.json", plan)
            art.save_references(self.root, plan, "midjourney")
            wide = self.root / "episode" / "edit-0"
            wide.mkdir(parents=True)
            art.prepare_art(wide, plan, False, "midjourney", idle, idle)
            self.assertEqual(draw.call_count, 6)
            self.assertEqual(draw.call_args.args[1]["aspect_ratio"], "16:9")
            mj.assert_called_once()
            (self.work / "shot-02" / "art.jpg").write_bytes(b"changed")
            with self.assertRaisesRegex(ProductionError, "changed"):
                art.prepare_art(wide, plan, False, "midjourney", idle, idle)

    def test_concurrent_order_and_stop(self):
        barrier = threading.Barrier(4, timeout=5)

        def overlap(n, check):
            barrier.wait()
            return n

        self.assertEqual(art.parallel(range(4), overlap, idle), list(range(4)))
        started = []

        def fail(n, check):
            started.append(n)
            raise ProductionError("No more work")

        with (
            patch.dict(os.environ, {"STUDIO_SCENE_CONCURRENCY": "1"}),
            self.assertRaisesRegex(ProductionError, "No more work"),
        ):
            art.parallel(range(8), fail, idle)
        self.assertEqual(started, [0])

    def test_casting_checks_existing_painting_and_locks_actual_design(self):
        first = self.work / "shot-01"
        first.mkdir()
        (first / "take-1.image").write_bytes(sample())
        plan = self.plan.model_dump()
        plan["screen_test"] = "A potter speaks."
        casting = art.Casting(
            **passed().model_dump(),
            character="Potter in green.",
            setting="An open studio.",
            shots=[{"visual": "Wide view.", "motion": "Waving."}] * 3,
        )

        def make(source, prompt, ratio, path, refs, check):
            self.assertIn("An open studio", prompt)
            self.assertEqual(refs[0], first / "art.jpg")
            path.write_bytes(sample())

        with (
            patch.object(art, "draw", side_effect=make) as draw,
            patch.object(
                art, "editor", side_effect=[casting, passed(), passed()]
            ) as inspect,
        ):
            from copy import deepcopy

            for _ in range(2):
                working = deepcopy(plan)
                art.prepare_art(self.work, working, True, "fal", idle, idle)
                self.assertEqual(working["characters"]["lead"], "Potter in green.")
                self.assertEqual(working["scenes"][1]["motion"], "Waving.")
            self.assertEqual(draw.call_count, 2)
            self.assertEqual(inspect.call_count, 3)

    def test_same_speaker_closeup_reuses_only_checked_first_frame(self):
        plan = self.plan.model_dump()
        plan["screen_test"] = "A short introduction."
        plan["scenes"] = [plan["scenes"][0].copy() for _ in range(3)]
        casting = art.Casting(
            **passed().model_dump(),
            character="Potter in green.",
            setting="A bright studio.",
            shots=[{"visual": "A portrait.", "motion": "Waves once."}] * 3,
        )

        def make(source, prompt, ratio, path, refs, check):
            path.write_bytes(sample(split=path.parent.name == "shot-02"))

        with (
            patch.object(art, "draw", side_effect=make),
            patch.object(art, "editor", side_effect=[casting, passed()]),
        ):
            art.prepare_art(self.work, plan, True, "fal", idle, idle)
        self.assertEqual(
            (self.work / "shot-01/art.jpg").read_bytes(),
            (self.work / "shot-02/art.jpg").read_bytes(),
        )
        self.assertNotEqual(
            (self.work / "shot-02/take-1.image").read_bytes(),
            (self.work / "shot-02/art.jpg").read_bytes(),
        )
        self.assertEqual(
            art.json_file(self.work / "shot-02/coverage.json")["angle"], "closer"
        )

    def test_motion_check_blocks_topaz_on_drift(self):
        clip = self.work / "motion-0.mp4"
        still = self.work / "art.jpg"
        still.write_bytes(sample())
        save_json(clip.with_suffix(".receipt.json"), {"job": "one"})

        def check(url):
            render.check_motion(url, clip, still, 6, idle)

        with (
            patch.object(
                providers, "fal_result", return_value="https://fal.example/input"
            ) as fal,
            patch.object(render, "download_media"),
            patch.object(
                render,
                "ffmpeg",
                side_effect=lambda args: args[-1].write_bytes(sample()),
            ),
            patch.object(
                render,
                "editor",
                return_value=render.MotionReview(
                    consistent_people=False,
                    consistent_setting_and_style=True,
                    single_frame_no_artifacts=True,
                    reason="Wardrobe changed",
                ),
            ) as vision,
        ):
            for _ in range(2):
                with self.assertRaisesRegex(ProductionError, "Wardrobe changed"):
                    providers.fal_asset(
                        "veo", {}, clip, "video", idle, before_interpolation=check
                    )
            self.assertEqual(
                [call.args[0] for call in fal.call_args_list], ["veo", "veo"]
            )
            vision.assert_called_once()

    def test_mcp_protocol_with_saved_async_job_and_raw_image(self):
        # The production SDK sends HTTP JSON-RPC through a mock transport, with no network.
        calls = []
        picture = sample()

        def handler(request):
            self.assertEqual(request.headers["Authorization"], "Bearer fixture")
            if request.method != "POST":
                return httpx.Response(405)
            data = json.loads(request.content)
            method = data["method"]
            if method == "initialize":
                result = {
                    "protocolVersion": data["params"]["protocolVersion"],
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "fixture", "version": "1"},
                }
            elif method.startswith("notifications/"):
                return httpx.Response(202)
            elif method == "tools/list":
                result = {
                    "tools": [
                        {
                            "name": name,
                            "inputSchema": {
                                "type": "object",
                                "properties": {key: {"type": "string"} for key in keys},
                                "required": keys,
                            },
                        }
                        for name, keys in [
                            ("imagine", ["prompt", "aspect_ratio"]),
                            ("get_task", ["task_id"]),
                        ]
                    ]
                }
            else:
                self.assertEqual(method, "tools/call")
                name = data["params"]["name"]
                calls.append(name)
                args = data["params"]["arguments"]
                if name == "imagine":
                    self.assertEqual(args["aspect_ratio"], "9:16")
                    result = {
                        "content": [
                            {"type": "text", "text": json.dumps({"task_id": "42"})}
                        ]
                    }
                else:
                    self.assertEqual(args["task_id"], "42")
                    result = {
                        "content": [
                            {
                                "type": "image",
                                "mimeType": "image/jpeg",
                                "data": base64.b64encode(picture).decode(),
                            }
                        ]
                    }
            return httpx.Response(
                200, json={"jsonrpc": "2.0", "id": data["id"], "result": result}
            )

        client = httpx.AsyncClient

        def fake_client(**kw):
            return client(transport=httpx.MockTransport(handler), **kw)

        output = self.root / "one.image"
        with patch.object(httpx, "AsyncClient", side_effect=fake_client):
            midjourney.imagine("One frame", "9:16", output, None, idle)
            self.assertEqual(output.read_bytes(), picture)
            self.assertEqual(calls, ["imagine", "get_task"])
            output.unlink()
            midjourney.imagine("One frame", "9:16", output, None, idle)
            self.assertEqual(calls, ["imagine", "get_task", "get_task"])

    def test_mcp_no_unknown_hosts_or_double_charge(self):
        for url in (
            "http://mcp.example/file",
            "https://untrusted.example/file",
            "https://user:secret@cdn.midjourney.com/file",
        ):
            with self.assertRaises(ProductionError):
                midjourney.image_url(url)
        (self.root / "one.sending").touch()
        with self.assertRaisesRegex(ProductionError, "interrupted"):
            midjourney.imagine("test", "9:16", self.root / "one.image", None, idle)

    def test_checked_mixed_preview_with_real_encoder(self):
        """Exercise Nano Banana, avatar and Veo request shapes without paid calls."""
        recording = self.root / "speech.mp3"
        silent = self.root / "animation.mp4"
        render.ffmpeg(
            ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono", "-t", "6", recording]
        )
        render.ffmpeg(
            [
                "-f",
                "lavfi",
                "-i",
                "color=c=navy:s=144x256:r=60",
                "-t",
                "6.067",
                "-c:v",
                "libx264",
                "-threads",
                "1",
                silent,
            ]
        )

        def speak(text, *_):
            return recording.read_bytes(), {
                "characters": [text],
                "character_start_times_seconds": [0],
                "character_end_times_seconds": [1],
            }

        def still(model, payload, path, kind, check):
            self.assertEqual(
                model,
                "fal-ai/nano-banana-pro"
                if path.parent.name == "shot-01"
                else "fal-ai/nano-banana-pro/edit",
            )
            self.assertEqual(payload["aspect_ratio"], "9:16")
            path.write_bytes(sample())

        calls = []

        def film(model, payload, path, kind, check, *, before_interpolation):
            calls.append(model)
            self.assertTrue(payload["image_url"].startswith("data:image/jpeg;base64,"))
            if "veo" in model:
                self.assertEqual(payload["duration"], "8s")
                self.assertEqual(payload["resolution"], "1080p")
                self.assertFalse(payload["generate_audio"])
            else:
                self.assertTrue(
                    payload["audio_url"].startswith("data:audio/wav;base64,")
                )
            save_json(path.with_suffix(".receipt.json"), {"id": path.parent.name})
            before_interpolation("fixture")
            path.hardlink_to(silent)

        with (
            patch.object(render, "plan_cut", return_value=self.plan),
            patch.object(render, "record_scene", side_effect=speak),
            patch.object(art, "fal_asset", side_effect=still),
            patch.object(art, "editor", return_value=passed()),
            patch.object(
                render,
                "editor",
                return_value=render.MotionReview(
                    consistent_people=True,
                    consistent_setting_and_style=True,
                    single_frame_no_artifacts=True,
                    reason="",
                ),
            ) as motion,
            patch.object(
                render,
                "download_media",
                side_effect=lambda url, path: path.write_bytes(silent.read_bytes()),
            ),
            patch.object(render, "fal_asset", side_effect=film),
        ):
            render.assemble(self.root, "story", "voice", True, idle, source="fal")
        self.assertCountEqual(
            calls,
            ["fal-ai/veo3.1/image-to-video"] * 2
            + ["fal-ai/sync-lipsync/v3/image-to-video"],
        )
        self.assertEqual(motion.call_count, 3)
        self.assertTrue((self.root / "short.mp4").exists())
        self.assertFalse((self.root / "episode.mp4").exists())
        cues = (self.root / "short.vtt").read_text()
        self.assertLess(cues.index("Clay."), cues.index("Water."))
        self.assertLess(cues.index("Water."), cues.index("Earth."))
