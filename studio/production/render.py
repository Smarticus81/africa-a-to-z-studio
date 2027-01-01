"""Speech-led assembly. Every paid scene and completed cut is checkpointed on disk."""

import json
import math
import os
import subprocess
import time

from .providers import (
    LIMITED_ACCOUNT_CHECK,
    ProductionError,
    atomic_file,
    check_speech_access,
    check_voice_account,
    fal_asset,
    json_file,
    media_uri,
    narrate,
    plan_cut,
    save_json,
)
from .queue import init, voice_id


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
            (i - start > 38 and char.isspace()) or (i - start > 12 and char in ".!?")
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


def validated_cut(path, short):
    info = probe(path)
    video = next(s for s in info["streams"] if s["codec_type"] == "video")
    audio = next(s for s in info["streams"] if s["codec_type"] == "audio")
    seconds = float(info["format"]["duration"])
    lo, hi = (15, 30) if short else (360, 480)
    size = (1080, 1920) if short else (1920, 1080)
    if not lo <= seconds <= hi or (video["width"], video["height"]) != size:
        raise ProductionError("The encoded cut did not meet its delivery profile.")
    if abs(float(video["duration"]) - float(audio["duration"])) > 0.15:
        raise ProductionError(
            "Voice and picture durations differ. The cut needs another render."
        )
    ffmpeg(["-i", path, "-f", "null", "-"])


def shots_with_audio(folder, brief, short, voice, progress):
    feedback = None
    for attempt in range(3):
        work = folder / ("edit-" + str(attempt))
        work.mkdir(exist_ok=True)
        plan_path = work / "script.json"
        if not plan_path.exists():
            progress(
                "Adapting the script for the " + ("preview" if short else "episode")
            )
            save_json(plan_path, plan_cut(brief, short, feedback).model_dump())
        plan = json_file(plan_path)
        times = []
        for n, scene in enumerate(plan["scenes"], 1):
            path = work / f"shot-{n:02}"
            path.mkdir(exist_ok=True)
            speech = path / "speech.mp3"
            alignment = path / "timing.json"
            if not speech.exists() or not alignment.exists():
                progress(f"Recording narration {n} of {len(plan['scenes'])}")
                raw, timing = narrate(scene["narration"], voice)
                save_json(alignment, timing)
                atomic_file(speech, raw)
            times.append(duration(speech))
        target = 24 if short else 420
        ratio = sum(times) / target
        # Prefer natural speech. Adjust speed only as needed to keep a margin at the runtime boundaries.
        lower, upper = (16, 29) if short else (365, 474)
        speed = sum(times) / min(upper, max(lower, sum(times)))
        if 0.85 <= speed <= 1.16 and max(times) / speed <= 55:
            return work, plan, times, speed
        feedback = f"The last script ran {sum(times):.0f} seconds. Aim for {target} seconds. Scale spoken word count by {1 / ratio:.2f}. Limit each scene to at most 45 seconds."
    raise ProductionError(
        "Three readings missed the requested runtime. Edit the script length and start a new cut."
    )


def assemble(folder, brief, voice, short, tick):
    label = "short" if short else "episode"
    final = folder / f"{label}.mp4"
    if final.exists():
        return
    cut = folder / label
    cut.mkdir(exist_ok=True)

    def update(msg):
        tick(("Preview" if short else "Episode") + " · " + msg)

    work, plan, times, speed = shots_with_audio(cut, brief, short, voice, update)
    w, h = (1080, 1920) if short else (1920, 1080)
    ratio = "9:16" if short else "16:9"
    master = folder / "presenter.jpg"
    still_model = os.getenv("STUDIO_IMAGE_MODEL", "fal-ai/flux-2-pro")
    scene_model = os.getenv("STUDIO_SCENE_MODEL", "fal-ai/nano-banana-pro/edit")
    avatar_model = os.getenv("STUDIO_SYNC_MODEL", "fal-ai/kling-video/ai-avatar/v2/pro")
    motion_model = os.getenv(
        "STUDIO_MOTION_MODEL", "fal-ai/kling-video/v3/pro/image-to-video"
    )
    silent_tick = lambda: tick(None)
    update("Designing the presenter")
    fal_asset(
        still_model,
        {
            "prompt": "Original cinematic educational film, natural light. Single adult presenter, visible face, frontal medium portrait. "
            + plan["presenter"],
            "image_size": "portrait_4_3",
            "output_format": "jpeg",
        },
        master,
        "image",
        silent_tick,
    )
    segments = []
    cues = []
    offset = 0.0
    for n, (scene, seconds) in enumerate(zip(plan["scenes"], times), 1):
        path = work / f"shot-{n:02}"
        update(f"Animating scene {n} of {len(times)}")
        still = path / "art.jpg"
        presenter = scene["framing"] == "presenter"
        direction = (
            "Show the same single adult presenter in the reference, face toward camera, mouth unobstructed. "
            if presenter
            else "Cutaway of the setting or action in this story. No speaking faces. Use the reference for visual continuity. "
        )
        fal_asset(
            scene_model,
            {
                "prompt": direction + scene["visual"],
                "image_urls": [media_uri(master, "image/jpeg")],
                "aspect_ratio": ratio,
                "output_format": "jpeg",
                "resolution": "2K",
            },
            still,
            "image",
            silent_tick,
        )
        audio = path / "paced.mp3"
        if not audio.exists():
            temp = path / "pace.part.mp3"
            ffmpeg(
                [
                    "-i",
                    path / "speech.mp3",
                    "-af",
                    f"atempo={speed:.8f},aresample=48000",
                    "-b:a",
                    "192k",
                    temp,
                ]
            )
            temp.replace(audio)
        frames = math.ceil(duration(audio) * 24)
        length = frames / 24
        segment = path / "segment.mp4"
        if not segment.exists():
            if presenter:
                video = path / "performance.mp4"
                fal_asset(
                    avatar_model,
                    {
                        "image_url": media_uri(still, "image/jpeg"),
                        "audio_url": media_uri(audio, "audio/mpeg"),
                        "prompt": "Single continuous close-up. Precise lip articulation, subtle natural expression and gestures.",
                    },
                    video,
                    "video",
                    silent_tick,
                )
                picture = ["-i", video]
            else:
                # Generate enough camera coverage for the full line, without repeating or freezing a shot.
                clips = []
                for k in range(math.ceil(length / 10)):
                    clip = path / f"motion-{k}.mp4"
                    motion = [
                        "Wide establishing shot",
                        "Detail insert",
                        "Gentle tracking movement",
                        "Overhead view",
                        "Reverse angle",
                        "Wide closing composition",
                    ][k % 6]
                    fal_asset(
                        motion_model,
                        {
                            "start_image_url": media_uri(still, "image/jpeg"),
                            "duration": "10",
                            "prompt": motion + ". " + scene["visual"],
                            "generate_audio": False,
                        },
                        clip,
                        "video",
                        silent_tick,
                    )
                    clips.append(clip.name)
                (path / "coverage.txt").write_text(
                    "".join("file '" + c + "'\n" for c in clips)
                )
                picture = ["-f", "concat", "-safe", "1", "-i", path / "coverage.txt"]
            transform = f"fps=24,scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},setsar=1,tpad=stop_mode=clone:stop_duration=1"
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
                    "fast",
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
        segments.append(segment)
        cues.extend(phrases(json_file(path / "timing.json"), offset, speed))
        offset += length
    update("Finishing picture, sound and captions")
    vtt = folder / f"{label}.vtt"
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
    listing = cut / "timeline.txt"
    listing.write_text(
        "".join("file '" + str(s.relative_to(cut)) + "'\n" for s in segments)
    )
    tmp = folder / f"{label}.part.mp4"
    # Social players frequently strip caption tracks. Burn the short's captions into its vertical safe area.
    video_args = ["-c:v", "copy"]
    if short:
        video_args = [
            "-vf",
            f"subtitles=filename='{vtt}':force_style='Fontname=DejaVu Sans,Fontsize=15,Outline=1,MarginV=36,Alignment=2'",
            "-c:v",
            "libx264",
            "-crf",
            "18",
            "-threads",
            "2",
            "-preset",
            "fast",
        ]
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
            *video_args,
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


def archive(folder, job):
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
    for name in ("short.mp4", "short.vtt", "episode.mp4", "episode.vtt"):
        client.upload_file(
            str(folder / name),
            os.environ["STUDIO_S3_BUCKET"],
            f"productions/{job}/{name}",
        )


def work(store):
    """Single Railway replica with one sequential paid-media worker."""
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


def run_jobs(store):
    diagnose_paused_narration(store)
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
            for short in (True, False):
                assemble(folder, row["brief"], selected, short, tick)
            tick("Saving the finished videos")
            archive(folder, row["id"])
            with store.connect() as db:
                db.execute(
                    "UPDATE productions SET state='ready',step='Both videos are ready',error=NULL WHERE id=? AND state='working'",
                    (row["id"],),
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
