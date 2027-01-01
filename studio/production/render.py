"""Speech-led assembly. Every paid scene and completed cut is checkpointed on disk."""

import json
import logging
import math
import os
import subprocess
import tempfile
import time
from fractions import Fraction
from pathlib import Path
from threading import Lock, Semaphore

from PIL import Image
from pydantic import BaseModel, ConfigDict, Field

from .art import (
    digest,
    panel_reason,
    parallel,
    prepare_art,
    preview_refs,
    save_references,
)
from .providers import (
    ANIMATION_STYLE,
    DELIVERY_FPS,
    LEGACY_SYNC_ERROR,
    LIMITED_ACCOUNT_CHECK,
    SYNC_PORTRAIT,
    ProductionError,
    VoicePlanError,
    atomic_file,
    check_speech_access,
    check_voice_account,
    diagnose_sync_receipt,
    download_media,
    editor,
    fal_asset,
    fal_narrate,
    fal_result,
    json_file,
    media_uri,
    narrate,
    plan_cut,
    save_json,
)
from .queue import NARRATORS, first_recording, init, preview_digest, voice_id


def ffmpeg(args):
    result = subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-y",
            "-v",
            "error",
            "-filter_threads",
            "1",
            *map(str, args),
        ],
        capture_output=True,
        check=False,
        timeout=1800,
    )
    if result.returncode:
        raise ProductionError(
            "The media encoder could not assemble this scene. Check the source clip and retry."
        )


def probe(path):
    out = subprocess.check_output(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_streams",
            "-show_format",
            "-of",
            "json",
            str(path),
        ],
        timeout=45,
    )
    return json.loads(out)


def duration(path):
    return float(probe(path)["format"]["duration"])


def verify_sync_timing(clip, seconds):
    """Check the actual picture track. A padded audio stream can mask missing video."""
    video = next(
        (s for s in probe(clip)["streams"] if s["codec_type"] == "video"), None
    )
    if (
        not video
        or abs(float(video.get("start_time", 0))) > 0.08
        or abs(float(video.get("duration", 0)) - seconds) > 0.10
    ):
        raise ProductionError(
            "Lip sync stopped because the picture timing differs from the recording. Review the saved shot."
        )


def bind_sync(clip, still, audio):
    """Never reuse a saved mouth performance with a different voice or face."""
    path = clip.with_suffix(".inputs.json")
    keys = {"face": digest(still.read_bytes()), "audio": digest(audio.read_bytes())}
    if path.exists():
        if json_file(path) != keys:
            raise ProductionError(
                "The face or recording changed after lip sync. Start a fresh take."
            )
    else:
        save_json(path, keys)


def portrait_inputs(still, audio):
    return {
        "image_url": media_uri(still, "image/jpeg"),
        "audio_url": media_uri(audio, "audio/wav"),
    }


def test_line(folder, recording, tick):
    """One saved line only. Never invoke the editor, narration or episode worker."""
    output = folder / "lip-test.mp4"
    if output.is_file():
        return
    opening = folder / "opening.jpg"
    if not recording.is_file() or not opening.is_file():
        raise ProductionError(
            "This test needs a saved opening frame and Scene 1 recording."
        )
    length = duration(recording)
    if not 1 <= length <= 8.01:
        raise ProductionError("Use an opening line of up to eight seconds.")
    tick("Matching the opening line to the saved face with Sync 3")
    clip = folder / "line.mp4"
    bind_sync(clip, opening, recording)
    if not clip.exists():
        url = fal_result(
            SYNC_PORTRAIT,
            portrait_inputs(opening, recording),
            folder / "line.receipt.json",
            "video",
            lambda: tick(None),
        )
        tick(None)
        download_media(url, clip)
    verify_sync_timing(clip, length)
    tick("Checking the timing of the first line")
    tmp = folder / "lip-test.part.mp4"
    ffmpeg(
        [
            "-i",
            clip,
            "-i",
            recording,
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-movflags",
            "+faststart",
            "-t",
            f"{length:.7f}",
            tmp,
        ]
    )
    verify_sync_timing(tmp, length)
    ffmpeg(["-i", tmp, "-f", "null", "-"])
    tmp.replace(output)


def subtitle_time(sec):
    ms = round(max(0, sec) * 1000)
    return (
        f"{ms // 3600000:02}:{ms // 60000 % 60:02}:{ms // 1000 % 60:02}.{ms % 1000:03}"
    )


def phrases(alignment, offset, speed):
    chars = alignment["characters"]
    starts = alignment["character_start_times_seconds"]
    ends = alignment["character_end_times_seconds"]
    if len(chars) != len(starts) or len(starts) != len(ends):
        raise ProductionError("Narration timing was incomplete.")
    result = []
    start = 0
    for i, char in enumerate(chars):
        phrase = "".join(chars[start : i + 1])
        if i + 1 < len(chars) and not (
            (i - start > 30 and char.isspace()) or (i - start > 12 and char in ".!?")
        ):
            continue
        if phrase.strip():
            result.append(
                (
                    offset + starts[start] / speed,
                    offset + ends[i] / speed,
                    phrase.strip(),
                )
            )
        start = i + 1
    return result


def write_cues(vtt, cues, offset):
    from html import escape

    atomic_file(
        vtt,
        (
            "WEBVTT\n\n"
            + "\n\n".join(
                f"{subtitle_time(a)} --> {subtitle_time(min(b, offset))}\n{escape(txt)}"
                for a, b, txt in cues
                if a < offset
            )
            + "\n"
        ).encode(),
    )


def validated_cut(path, short):
    info = probe(path)
    video = next(s for s in info["streams"] if s["codec_type"] == "video")
    audio = next(s for s in info["streams"] if s["codec_type"] == "audio")
    seconds = float(info["format"]["duration"])
    lo, hi = (15, 30) if short else (360, 480)
    size = (1080, 1920) if short else (1920, 1080)
    if (
        not lo <= seconds <= hi
        or (video["width"], video["height"]) != size
        # The concat demuxer rounds shot offsets to microseconds. An MP4
        # timescale tick of rounding must not invalidate a 60 fps timeline.
        or abs(Fraction(video["avg_frame_rate"]) - DELIVERY_FPS) > 0.01
    ):
        raise ProductionError("The encoded cut did not meet its delivery profile.")
    if abs(float(video["duration"]) - float(audio["duration"])) > 0.15:
        raise ProductionError(
            "Voice and picture durations differ. The cut needs another render."
        )
    ffmpeg(["-i", path, "-f", "null", "-"])


def record_scene(text, voice, folder, path, progress):
    # Only use the alternative billing route for our public catalog. Keep
    # clones private, and never retry ambiguous errors through a second API.
    route = folder.parent / "narration-route.json"
    public = any(voice == item[1] for item in NARRATORS.values())
    if not route.exists():
        try:
            return narrate(text, voice)
        except VoicePlanError:
            if (
                not public
                or not os.getenv("FAL_KEY")
                or os.getenv("STUDIO_SPEECH_MODEL", "eleven_v4") != "eleven_v4"
            ):
                raise
            save_json(route, {"voice": voice, "provider": "fal"})
    if not public or json_file(route) != {"voice": voice, "provider": "fal"}:
        raise ProductionError(
            "The saved narration route has changed. Generate a fresh preview."
        )
    progress("Recording the same ElevenLabs narrator via fal")
    return fal_narrate(
        text,
        voice,
        path,
        lambda: progress("Recording the same ElevenLabs narrator via fal"),
    )


def shots_with_audio(folder, brief, short, voice, progress, prepare=None):
    feedback = None
    for attempt in range(3):
        work = folder / ("edit-" + str(attempt))
        work.mkdir(exist_ok=True)
        plan_path = work / "script.json"
        if not plan_path.exists():
            progress(
                "Adapting the script for the " + ("preview" if short else "episode")
            )
            preview = None if short else json_file(folder.parent / "preview-plan.json")
            if attempt:
                preview = json_file(folder / "edit-0" / "script.json")
            opening = folder.parent / "opening.jpg"
            options = (
                {"images": [media_uri(opening, "image/jpeg")]}
                if short and not attempt and opening.exists()
                else {}
            )
            plan = plan_cut(brief, short, feedback, preview, **options).model_dump()
            plan["scenes"][0]["framing"] = "presenter"
            if preview:
                plan["presenter"] = preview["presenter"]
                plan["art_direction"] = preview.get("art_direction", "")
            if attempt:
                if len(plan["scenes"]) != len(preview["scenes"]):
                    raise ProductionError(
                        "The new reading changed the scene count. Revise the script length."
                    )
                plan["scenes"] = [
                    {**old, "narration": new["narration"]}
                    for old, new in zip(preview["scenes"], plan["scenes"])
                ]
            save_json(plan_path, plan)
        plan = json_file(plan_path)
        if prepare and short and not attempt:
            prepare(work, plan)
        times = []
        for n, scene in enumerate(plan["scenes"], 1):
            path = work / f"shot-{n:02}"
            path.mkdir(exist_ok=True)
            speech = path / "speech.mp3"
            alignment = path / "timing.json"
            if not speech.exists() or not alignment.exists():
                progress(f"Recording narration {n} of {len(plan['scenes'])}")
                raw, timing = record_scene(
                    scene["narration"], voice, folder, path, progress
                )
                save_json(alignment, timing)
                atomic_file(speech, raw)
            times.append(duration(speech))
        target = 24 if short else 420
        ratio = sum(times) / target
        # Prefer natural speech. Adjust speed only as needed to keep a margin at the runtime boundaries.
        lower, upper = (16, 29) if short else (365, 474)
        speed = sum(times) / min(upper, max(lower, sum(times)))
        if 0.85 <= speed <= 1.16 and max(times) / speed <= 55:
            if prepare:
                if short and attempt:
                    for n in range(1, len(times) + 1):
                        still = f"shot-{n:02}/art.jpg"
                        atomic_file(
                            work / still, (folder / "edit-0" / still).read_bytes()
                        )
                    save_json(
                        folder / "active.json", {"edit": work.name, "count": len(times)}
                    )
                if not short:
                    prepare(work, plan)
            return work, plan, times, speed
        feedback = f"The last script ran {sum(times):.0f} seconds. Aim for {target} seconds. Scale spoken word count by {1 / ratio:.2f}. Limit each scene to at most 45 seconds. Rewrite narration only. Preserve exactly {len(times)} scenes, their order, subjects and action."
    raise ProductionError(
        "Three readings missed the requested runtime. Edit the script length and start a new cut."
    )


def continuation_frame(clip):
    """Hand the final pose to the next clip so a long action doesn't restart."""
    frame = clip.with_suffix(".last.jpg")
    if not frame.exists():
        # Only decode the tail. The image muxer overwrites its target for
        # each frame, leaving the final decoded frame in display order.
        tmp = frame.with_suffix(".part.jpg")
        ffmpeg(["-sseof", "-0.25", "-i", clip, "-an", "-q:v", "2", "-update", "1", tmp])
        tmp.replace(frame)
    return frame


class MotionReview(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    consistent_people: bool
    consistent_setting_and_style: bool
    single_frame_no_artifacts: bool
    reason: str = Field(max_length=320)


def check_motion(url, clip, still, seconds, check):
    """Sample the actual animated frames before paying for interpolation."""
    review = clip.with_suffix(".review.json")
    key = digest(still.read_bytes() + clip.with_suffix(".receipt.json").read_bytes())
    if review.exists():
        result = json_file(review)
        if key != result["key"]:
            raise ProductionError(
                "A clip changed after its visual check. Generate a fresh preview."
            )
        reason = result["reason"]
    else:
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp) / "source.mp4"
            download_media(url, raw)
            images = [media_uri(still, "image/jpeg")]
            reason = ""
            for fraction in (0.35, 0.87):
                check()
                frame = Path(tmp) / f"sample-{fraction}.jpg"
                ffmpeg(
                    [
                        "-ss",
                        f"{seconds * fraction:.3f}",
                        "-i",
                        raw,
                        "-frames:v",
                        "1",
                        "-vf",
                        "scale=-2:720",
                        "-q:v",
                        "2",
                        frame,
                    ]
                )
                if not frame.exists():
                    raise ProductionError(
                        "The provider clip ended before the animation check."
                    )
                with Image.open(frame) as image:
                    reason = panel_reason(image)
                if reason:
                    break
                images.append(media_uri(frame, "image/jpeg"))
            if not reason:
                check()
                verdict = editor(
                    "The first image is a checked starting frame. The remaining images are samples of ONE continuous animated shot. "
                    "Compare the samples to the first. Reject panel layouts, newly appearing figures, face or clothing swaps, "
                    "broken anatomy, altered architecture, abrupt style changes, text or glitches. Allow natural motion, "
                    "changing expressions, camera movement and action that changes a prop. Give a concise reason for any failure.",
                    {"task": "animation continuity"},
                    MotionReview,
                    images=images,
                )
                if not (
                    verdict.consistent_people
                    and verdict.consistent_setting_and_style
                    and verdict.single_frame_no_artifacts
                ):
                    reason = (
                        verdict.reason.strip()
                        or "The movement changed the approved design."
                    )
        save_json(review, {"key": key, "reason": reason})
    if reason:
        raise ProductionError(
            f"Animation check stopped scene {int(clip.parent.name.split('-')[-1])} before interpolation. {reason} Generate a new preview with revised direction."
        )


def assemble(folder, brief, voice, short, tick, source="midjourney"):
    label = "short" if short else "episode"
    final = folder / f"{label}.mp4"
    if final.exists():
        return
    cut = folder / label
    cut.mkdir(exist_ok=True)

    def update(msg):
        tick(("Preview" if short else "Episode") + " · " + msg)

    def prepare(work, plan):
        prepare_art(work, plan, short, source, update, lambda: tick(None))

    if not short:
        preview_refs(folder, source)
    work, plan, times, speed = shots_with_audio(
        cut, brief, short, voice, update, prepare
    )
    if short:
        save_json(folder / "preview-plan.json", plan)
        save_references(folder, plan, source)
    w, h = (1080, 1920) if short else (1920, 1080)
    avatar_model = os.getenv("STUDIO_SYNC_MODEL", SYNC_PORTRAIT)
    motion_model = os.getenv("STUDIO_MOTION_MODEL", "fal-ai/veo3.1/image-to-video")
    encoding = Semaphore(1)
    progress_lock = Lock()
    completed = 0

    def animate(n, silent_tick):
        nonlocal completed
        scene = plan["scenes"][n - 1]
        path = work / f"shot-{n:02}"
        still = path / "art.jpg"
        presenter = scene["framing"] == "presenter"
        audio = path / "paced.wav"
        if not audio.exists():
            temp = path / "pace.part.wav"
            ffmpeg(
                [
                    "-i",
                    path / "speech.mp3",
                    "-af",
                    f"atempo={speed:.8f},aresample=48000",
                    "-ac",
                    "1",
                    "-c:a",
                    "pcm_s16le",
                    temp,
                ]
            )
            temp.replace(audio)
        length = math.ceil(duration(audio) * DELIVERY_FPS) / DELIVERY_FPS
        segment = path / "segment.mp4"
        local_cues = phrases(json_file(path / "timing.json"), 0, speed)
        if not segment.exists():
            silent_tick()
            if presenter:
                video = path / "performance.mp4"
                bind_sync(video, still, audio)
                payload = portrait_inputs(still, audio)
                if avatar_model != SYNC_PORTRAIT:
                    payload["prompt"] = (
                        "One continuous 3D performance, preserve the face, textured curls, fabric and lighting. "
                        "Match the supplied voice. Seal lips for M, B and P, shape vowels and relax during pauses. "
                        "Let the eyes lead the head and settle after one gesture. Keep the face forward and lips clear. "
                        + scene.get("motion", "")[:500]
                    )
                fal_asset(
                    avatar_model,
                    payload,
                    video,
                    "video",
                    silent_tick,
                    before_interpolation=lambda url: check_motion(
                        url, video, still, length, silent_tick
                    ),
                )
                verify_sync_timing(video, length)
                picture = ["-i", video]
            else:
                # Generate enough camera coverage for the full line, without repeating or freezing a shot.
                clips = []
                # The encoder has a short end hold for sub-frame and audio padding.
                # Do not buy a second eight-second generation for an audio tail.
                clip_count = max(1, math.ceil((length - 0.12) / 8))

                for k in range(clip_count):
                    clip = path / f"motion-{k}.mp4"
                    motion = (
                        scene.get("motion")
                        or "Follow the main action with one measured tracking move"
                    )
                    start = continuation_frame(path / clips[-1]) if k else still
                    if k:
                        motion = "Continue the action from this exact pose. " + motion
                    fal_asset(
                        motion_model,
                        {
                            "image_url": media_uri(start, "image/jpeg"),
                            "duration": "8s",
                            "aspect_ratio": "9:16" if short else "16:9",
                            "resolution": "1080p",
                            "prompt": ANIMATION_STYLE
                            + motion
                            + f". Land the key action within {min(7, max(1, length - k * 8 - 0.5)):.1f} seconds. "
                            "Preserve all face shapes, clothing, props, spatial relationships and colors from the supplied frame. "
                            "Continuous purposeful movement from the first frame, expressive timing, "
                            "anticipation, weight and follow-through. Preserve the tactile 3D materials and lighting. "
                            "One uninterrupted shot, no cuts or speaking faces.",
                            "negative_prompt": "panels, split screen, collage, cuts, morphing, live action, static frames, motionless illustration, slideshow, repeated loops, face distortion, flicker, text",
                            "generate_audio": False,
                        },
                        clip,
                        "video",
                        silent_tick,
                        before_interpolation=lambda url, clip=clip, k=k: check_motion(
                            url, clip, still, min(8, length - 8 * k), silent_tick
                        ),
                    )
                    clips.append(clip.name)
                (path / "coverage.txt").write_text(
                    "".join("file '" + c + "'\n" for c in clips)
                )
                picture = ["-f", "concat", "-safe", "1", "-i", path / "coverage.txt"]
            for clip in [video] if presenter else [path / name for name in clips]:
                stream = next(
                    s for s in probe(clip)["streams"] if s["codec_type"] == "video"
                )
                if float(Fraction(stream["avg_frame_rate"])) < DELIVERY_FPS - 0.1:
                    raise ProductionError(
                        "The animation provider returned a lower frame rate than requested. Check the interpolation job."
                    )
            transform = f"fps={DELIVERY_FPS},scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},setsar=1,tpad=stop_mode=clone:stop_duration=0.25"
            if short:
                captions = path / "captions.vtt"
                write_cues(captions, local_cues, length)
                transform += f",subtitles=filename='{captions}':force_style='Fontname=DejaVu Sans,Fontsize=11,Outline=1,MarginV=24,Alignment=2'"
            with encoding:
                silent_tick()
                tmp = path / "segment.part.mp4"
                ffmpeg(
                    [
                        *picture,
                        "-i",
                        audio,
                        "-map",
                        "0:v:0",
                        "-map",
                        "1:a:0",
                        "-vf",
                        transform,
                        "-af",
                        "apad",
                        "-t",
                        f"{length:.8f}",
                        "-c:v",
                        "libx264",
                        "-preset",
                        "veryfast",
                        "-crf",
                        "18",
                        "-threads",
                        "2",
                        "-pix_fmt",
                        "yuv420p",
                        "-c:a",
                        "aac",
                        "-ac",
                        "2",
                        "-ar",
                        "48000",
                        "-b:a",
                        "192k",
                        tmp,
                    ]
                )
            picture_stream = next(
                s for s in probe(tmp)["streams"] if s["codec_type"] == "video"
            )
            if abs(float(picture_stream["duration"]) - length) > 0.1:
                raise ProductionError(
                    "A generated scene ended before the narration. Review the scene before retrying."
                )
            tmp.replace(segment)
        with progress_lock:
            completed += 1
            update(f"Animating · {completed} of {len(times)} scenes ready")
        return segment, length, local_cues

    update(f"Animating {len(times)} checked scenes")
    results = parallel(range(1, len(times) + 1), animate, lambda: tick(None))
    segments = []
    cues = []
    offset = 0.0
    for segment, length, local_cues in results:
        segments.append(f"file '{segment.relative_to(cut)}'\nduration {length:.9f}\n")
        cues.extend(
            (start + offset, min(end, length) + offset, text)
            for start, end, text in local_cues
            if start < length
        )
        offset += length
    update("Finishing picture, sound and captions")
    vtt = folder / f"{label}.vtt"
    write_cues(vtt, cues, offset)
    listing = cut / "timeline.txt"
    listing.write_text("".join(segments))
    tmp = folder / f"{label}.part.mp4"
    # Captions are already in each short scene. Remux the picture without another encode.
    ffmpeg(
        [
            "-f",
            "concat",
            "-safe",
            "1",
            "-i",
            listing,
            "-i",
            vtt,
            "-map",
            "0:v",
            "-map",
            "0:a",
            "-map",
            "1:0",
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            "-ar",
            "48000",
            "-b:a",
            "192k",
            "-c:s",
            "mov_text",
            "-movflags",
            "+faststart",
            tmp,
        ]
    )
    validated_cut(tmp, short)
    tmp.replace(final)


def archive(folder, job, short):
    if not os.getenv("STUDIO_S3_BUCKET"):
        return
    import boto3
    from botocore.config import Config

    client = boto3.client(
        "s3",
        endpoint_url=os.environ["STUDIO_S3_ENDPOINT"],
        region_name=os.environ["STUDIO_S3_REGION"],
        aws_access_key_id=os.environ["STUDIO_S3_ACCESS_KEY_ID"],
        aws_secret_access_key=os.environ["STUDIO_S3_SECRET_ACCESS_KEY"],
        config=Config(s3={"addressing_style": "virtual"}),
    )
    stem = "short" if short else "episode"
    for name in (stem + ".mp4", stem + ".vtt"):
        client.upload_file(
            str(folder / name),
            os.environ["STUDIO_S3_BUCKET"],
            f"productions/{job}/{name}",
        )


def work(store):
    """Run one production at a time, with bounded concurrency inside a cut."""
    init(store)
    with (store.directory / "production.lock").open("a+b") as lock:
        try:
            if os.name == "nt":
                import msvcrt

                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return
        run_jobs(store)


def diagnose_paused_narration(store):
    """Upgrade legacy errors once, without starting a render or sending a script."""
    legacy_error = "Narration returned HTTP 401. Check the provider account, credits and configured model."
    with store.connect() as db:
        paused = db.execute(
            "SELECT voice,error FROM productions WHERE state='paused' AND error IN (?,?) ORDER BY created DESC LIMIT 1",
            (legacy_error, LIMITED_ACCOUNT_CHECK),
        ).fetchone()
    if paused:
        message = paused["error"]
        if message == legacy_error:
            message = check_voice_account()
        if message == LIMITED_ACCOUNT_CHECK:
            try:
                message = check_speech_access(voice_id(store, paused["voice"]))
            except ProductionError as exc:
                message = str(exc)
        with store.connect() as db:
            db.execute(
                "UPDATE productions SET error=? WHERE state='paused' AND voice=? AND error IN (?,?)",
                (message, paused["voice"], legacy_error, LIMITED_ACCOUNT_CHECK),
            )


def unfinished_sync_receipts(folder):
    """Skip completed performances and shots already sent to interpolation."""
    if (folder / "line.receipt.json").is_file():
        yield folder / "line.receipt.json"
    for cut in ("short", "episode"):
        for receipt in sorted(
            (folder / cut).glob("edit-*/shot-*/performance.receipt.json")
        ):
            if not any(
                (receipt.parent / f"performance.{suffix}").exists()
                for suffix in ("mp4", "interpolation.json")
            ):
                yield receipt


def diagnose_paused_sync(store):
    # Older builds discarded fal's validation reason. Re-read only existing
    # results and leave both the receipts and paused state intact.
    with store.connect() as db:
        rows = db.execute(
            "SELECT id FROM productions WHERE state='paused' AND error=? ORDER BY created DESC LIMIT 5",
            (LEGACY_SYNC_ERROR,),
        ).fetchall()
    if rows:
        logging.getLogger(__name__).warning(
            "Sync 3 checking saved results for %d paused production(s)", len(rows)
        )
    for row in rows:
        folder = store.directory / "productions" / row["id"]
        messages = []
        for path in list(unfinished_sync_receipts(folder))[:4]:
            message = diagnose_sync_receipt(path)
            if message:
                messages.append(message)
        if messages:
            with store.connect() as db:
                db.execute(
                    "UPDATE productions SET error=? WHERE id=? AND state='paused' AND error=?",
                    (messages[0], row["id"], LEGACY_SYNC_ERROR),
                )


def run_jobs(store):
    diagnose_paused_narration(store)
    diagnose_paused_sync(store)
    with store.connect() as db:
        db.execute("UPDATE productions SET state='queued' WHERE state='working'")
    while True:
        with store.connect() as db:
            row = db.execute(
                "UPDATE productions SET state='working' WHERE id=("
                "SELECT id FROM productions WHERE state='queued' ORDER BY created LIMIT 1"
                ") AND state='queued' RETURNING *"
            ).fetchone()
        if not row:
            time.sleep(1)
            continue

        def tick(step, job_id=row["id"]):
            with store.connect() as db:
                status = db.execute(
                    "SELECT state FROM productions WHERE id=?", (job_id,)
                ).fetchone()[0]
                if status != "working":
                    raise ProductionError("Production stopped.")
                if step:
                    db.execute(
                        "UPDATE productions SET step=? WHERE id=? AND state='working'",
                        (step, job_id),
                    )

        try:
            folder = store.directory / "productions" / row["id"]
            folder.mkdir(exist_ok=True)
            selected = voice_id(store, row["voice"])
            with store.connect() as db:
                review = db.execute(
                    "SELECT * FROM production_reviews WHERE job=?", (row["id"],)
                ).fetchone()
            if not review or review["provider_id"] != selected:
                raise ProductionError(
                    "The narrator has changed. Generate a fresh preview."
                )
            with store.connect() as db:
                comparison = db.execute(
                    "SELECT 1 FROM scene_comparisons WHERE job=?", (row["id"],)
                ).fetchone()
                frame = db.execute(
                    "SELECT jpeg FROM job_openings JOIN portraits USING(digest) WHERE job=?",
                    (row["id"],),
                ).fetchone()
                line = db.execute(
                    "SELECT recording FROM line_tests WHERE job=?", (row["id"],)
                ).fetchone()
            if frame:
                atomic_file(folder / "opening.jpg", frame[0])
            if line:
                test_line(folder, first_recording(folder.parent, line[0]), tick)
                with store.connect() as db:
                    db.execute(
                        "UPDATE productions SET state='ready',step='First line · Sync 3',error=NULL WHERE id=? AND state='working'",
                        (row["id"],),
                    )
                continue
            if comparison:
                from .comparison import compare

                compare(folder, row["brief"], selected, tick)
                with store.connect() as db:
                    db.execute(
                        "UPDATE productions SET state='ready',step='Scene 1 · Model comparison',error=NULL WHERE id=? AND state='working'",
                        (row["id"],),
                    )
                continue
            short = review["approved_at"] is None
            if not short and (
                preview_digest(folder) != review["preview_sha256"]
                or not (folder / "preview-plan.json").is_file()
                or not (folder / "presenter.jpg").is_file()
            ):
                raise ProductionError(
                    "The approved preview or its artwork has changed. Generate a fresh preview."
                )
            tick(None)
            with store.connect() as db:
                artwork = db.execute(
                    "SELECT source FROM art_jobs WHERE job=?", (row["id"],)
                ).fetchone()
            if not artwork:
                raise ProductionError(
                    "This production predates visual checks. Generate a new preview."
                )
            assemble(
                folder, row["brief"], selected, short, tick, source=artwork["source"]
            )
            tick("Saving the preview" if short else "Saving the episode")
            archive(folder, row["id"], short)
            digest = preview_digest(folder) if short else None
            with store.connect() as db:
                if short:
                    db.execute(
                        "UPDATE production_reviews SET preview_sha256=? WHERE job=? AND approved_at IS NULL",
                        (digest, row["id"]),
                    )
                db.execute(
                    "UPDATE productions SET state=?,step=?,error=NULL WHERE id=? AND state='working'",
                    (
                        "awaiting_approval" if short else "ready",
                        "Preview ready for review"
                        if short
                        else "Both videos are ready",
                        row["id"],
                    ),
                )
        except Exception as exc:  # noqa: BLE001 - persist any per-job failure and keep serving the queue
            message = (
                str(exc)
                if isinstance(exc, ProductionError)
                else f"Production paused ({type(exc).__name__}). Check provider settings, then resume."
            )
            with store.connect() as db:
                db.execute(
                    "UPDATE productions SET state='paused',error=? WHERE id=? AND state='working'",
                    (message, row["id"]),
                )


if __name__ == "__main__":
    from ..store import Store

    work(Store())
