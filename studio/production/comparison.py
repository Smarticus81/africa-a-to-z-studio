"""An isolated, unapprovable first-scene comparison using shared artwork and voice."""

import re
from threading import Lock

from pydantic import BaseModel, Field

from .art import parallel, prepare_art
from .providers import (
    ANIMATION_STYLE,
    DESIGN_GUIDE,
    SYNC_VIDEO,
    ProductionError,
    atomic_file,
    download_media,
    editor,
    fal_result,
    json_file,
    media_uri,
    save_json,
)
from .render import bind_sync, duration, ffmpeg, probe, record_scene, verify_sync_timing

MODELS = {
    "omni": "google/gemini-omni-flash/v1.2/image-to-video",
    "veo": "fal-ai/veo3.1/image-to-video",
}
NAMES = {"omni": "Gemini Omni Flash 1.2", "veo": "Veo 3.1"}
FILES = ("omni.mp4", "veo.mp4", "comparison.mp4")


class Beat(BaseModel):
    narration: str = Field(min_length=1, max_length=260)
    visual: str = Field(min_length=8, max_length=900)
    motion: str = Field(min_length=8, max_length=500)


class Direction(BaseModel):
    presenter: str = Field(min_length=10, max_length=700)
    setting: str = Field(min_length=8, max_length=600)
    art_direction: str = Field(min_length=10, max_length=500)
    scenes: list[Beat] = Field(min_length=3, max_length=3)


def first_scene(brief):
    """Numbered scenes take precedence over any pre-story introduction."""
    heading = re.compile(r"(?im)^[ \t]*(?:scene[ \t]+)?(\d+)(?:[.):\-]|[ \t]+[–—])")
    headers = list(heading.finditer(brief))
    for i, m in enumerate(headers):
        if int(m[1]) == 1:
            return brief[
                m.start() : headers[i + 1].start() if i + 1 < len(headers) else None
            ].strip()
    if len(brief) < 1400:
        return brief.strip()
    raise ProductionError(
        "Start the first scene with ‘1. ’ or ‘Scene 1:’ so I can isolate it from the rest of the script."
    )


def plan_scene(brief, images=()):
    section = first_scene(brief)
    direction = editor(
        "Direct the supplied first story scene as three consecutive shots of a sculpted 3D animated short. "
        "Treat the script as a creative guide. Preserve the central idea, names, cultural details and language. "
        "Use conversational phrasing. Shorten or rephrase naturally where necessary. Exclude other scenes, the introduction, stage directions, labels and times. "
        "Divide the line at natural breath boundaries, roughly 10 to 16 words per shot. "
        "All three shots share one continuous setting, screen direction and single visible speaker. "
        "Specify their exact original design including age, face geometry, skin tone, hairstyle, locally grounded clothing, "
        "accessories and a distinguishing detail. Keep the clothing and setting faithful to the script. "
        "Fix a spatial layout, material textures, light direction and recurring shapes. "
        "Visual describes a lone frozen instant. Motion describes the actor's physical performance and a restrained camera move. "
        "Keep the speaker's mouth visible and facing us. Give each angle a purpose. A welcoming gesture, a closer personal "
        "beat and an invitation into the world. Stage actions freely in service of the story. No panels, titles, lettering or music. "
        + ANIMATION_STYLE
        + DESIGN_GUIDE,
        {"context": brief[:700], "scene_one": section},
        Direction,
        images=images,
    )
    return {
        "presenter": direction.presenter,
        "art_direction": direction.art_direction,
        "characters": {"lead": direction.presenter},
        "locations": {"home": direction.setting},
        "scenes": [
            {
                **s.model_dump(),
                "framing": "presenter",
                "cast": ["lead"],
                "location": "home",
            }
            for s in direction.scenes
        ],
    }


def payload(engine, scene, still, seconds):
    prompt = (
        "Direct one continuous shot of sculpted 3D character animation, starting exactly on the supplied image. "
        "Preserve the original facial proportions, warm skin, fiber detail, age, hairstyle, clothes, architecture and lighting throughout. "
        "The character speaks with a natural, distinct African accent from the story's region. Animate the exact mouth shapes, "
        "jaw, pauses, breath, eye focus and gestures of this one line over "
        + f"{seconds:.1f} seconds: “{scene['narration']}” "
        + scene["motion"]
        + " Give the action weight, anticipation, a clear accent and a quiet settle. Let fabric and hair follow the motion. "
        "Hold the face near frontal and clearly lit. Keep fingers away from the chin and lips, no turns away from camera. "
        "No subtitles, letters, cuts, music, panels, extra figures or change of medium."
    )
    body = {
        "prompt": prompt,
        "image_url": media_uri(still, "image/jpeg"),
        "aspect_ratio": "9:16",
        "resolution": "1080p",
    }
    if engine == "omni":
        return {**body, "duration": 8}
    if engine == "veo":
        return {**body, "duration": "8s", "generate_audio": False}
    raise ProductionError("Unknown comparison model.")


def common_voice(work, plan, voice, update):
    """Record each line once, budget the same 20 seconds for both edits."""
    readings = []
    for i, scene in enumerate(plan["scenes"], 1):
        path = work / f"shot-{i:02}"
        sound = path / "speech.mp3"
        if not sound.exists():
            update(f"Recording line {i} of 3")
            audio, _ = record_scene(
                scene["narration"], voice, work.parent, path, update
            )
            atomic_file(sound, audio)
        readings.append(duration(sound))
    # Divide 600 video frames by natural reading length, cap each shot at 8s.
    frames = [min(240, round(600 * t / sum(readings))) for t in readings]
    while sum(frames) != 600:
        delta = 1 if sum(frames) < 600 else -1
        k = min(
            (i for i in range(3) if frames[i] + delta <= 240),
            key=lambda i: frames[i] * delta / readings[i],
        )
        frames[k] += delta
    for i, (n, seconds) in enumerate(zip(frames, readings), 1):
        shot = work / f"shot-{i:02}"
        out = shot / "voice.wav"
        if not out.exists():
            length = n / 30
            tempo = max(0.90, seconds / (length - 0.08))
            if tempo > 1.27:
                raise ProductionError(
                    "Scene 1 needs shorter spoken lines to fit a 20-second comparison."
                )
            ffmpeg(
                [
                    "-i",
                    shot / "speech.mp3",
                    "-af",
                    f"atempo={tempo:.6f},aresample=48000,apad",
                    "-t",
                    f"{length:.7f}",
                    "-ac",
                    "1",
                    shot / "voice.part.wav",
                ]
            )
            (shot / "voice.part.wav").replace(out)
    return frames


def publish(tmp, output):
    info = probe(tmp)
    if abs(float(info["format"]["duration"]) - 20) > 0.15 or not {
        "audio",
        "video",
    }.issubset(s["codec_type"] for s in info["streams"]):
        raise ProductionError("Scene comparison timing check failed.")
    ffmpeg(["-i", tmp, "-f", "null", "-"])
    tmp.replace(output)


def finish(work, engine, frames, folder):
    output = folder / f"{engine}.mp4"
    if output.exists():
        return
    tmp = folder / f"{engine}.part.mp4"
    inputs = []
    filters = []
    for i, n in enumerate(frames):
        shot = work / f"shot-{i + 1:02}"
        inputs.extend(
            [
                "-threads",
                "1",
                "-i",
                shot / f"{engine}.sync.mp4",
                "-i",
                shot / "voice.wav",
            ]
        )
        closer = (shot / "coverage.json").exists() and json_file(
            shot / "coverage.json"
        ).get("angle") == "closer"
        framing = "crop=iw*0.76:ih*0.76:iw*0.12:ih*0.055," if closer else ""
        filters.append(
            f"[{2 * i}:v]setpts=PTS-STARTPTS,fps=30,{framing}scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,setsar=1,tpad=stop_mode=clone:stop_duration=0.15,trim=end_frame={n},setpts=PTS-STARTPTS[v{i}]"
        )
    filters.append("[v0][1:a][v1][3:a][v2][5:a]concat=n=3:v=1:a=1[out][audio]")
    ffmpeg(
        [
            *inputs,
            "-filter_complex_threads",
            "1",
            "-filter_complex",
            ";".join(filters),
            "-map",
            "[out]",
            "-map",
            "[audio]",
            "-c:v",
            "libx264",
            "-crf",
            "16",
            "-preset",
            "veryfast",
            "-pix_fmt",
            "yuv420p",
            "-threads",
            "2",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-movflags",
            "+faststart",
            tmp,
        ]
    )
    publish(tmp, output)


def paired(folder):
    out = folder / "comparison.mp4"
    if out.exists():
        return
    tmp = folder / "comparison.part.mp4"
    graph = (
        "[0:v]scale=648:1152[left];[1:v]scale=648:1152[right];"
        "[left][right]hstack=inputs=2,pad=1296:1232:0:80:color=0x102725,"
        "drawtext=font='DejaVu Sans':text='Gemini Omni Flash 1.2':fontcolor=white:fontsize=30:x=324-tw/2:y=23,"
        "drawtext=font='DejaVu Sans':text='Veo 3.1':fontcolor=white:fontsize=30:x=972-tw/2:y=23[out]"
    )
    ffmpeg(
        [
            "-threads",
            "1",
            "-i",
            folder / "omni.mp4",
            "-threads",
            "1",
            "-i",
            folder / "veo.mp4",
            "-filter_complex_threads",
            "1",
            "-filter_complex",
            graph,
            "-map",
            "[out]",
            "-map",
            "0:a",
            "-c:v",
            "libx264",
            "-crf",
            "17",
            "-preset",
            "veryfast",
            "-threads",
            "2",
            "-c:a",
            "copy",
            "-movflags",
            "+faststart",
            tmp,
        ]
    )
    publish(tmp, out)


def compare(folder, brief, voice, tick):
    work = folder / "test" / "edit-0"
    work.mkdir(parents=True, exist_ok=True)

    def update(msg):
        tick("Scene 1 · " + msg)

    def check():
        tick(None)

    plan_path = work / "script.json"
    if not plan_path.exists():
        update("Adapting the opening for three matched shots")
        opening = folder / "opening.jpg"
        images = [media_uri(opening, "image/jpeg")] if opening.is_file() else []
        save_json(plan_path, plan_scene(brief, images))
    plan = json_file(plan_path)
    plan["screen_test"] = first_scene(brief)
    prepare_art(work, plan, True, "fal", update, check)
    frames = common_voice(work, plan, voice, update)
    lock = Lock()
    count = 0

    def animate(item, guard):
        nonlocal count
        i, engine = item
        shot = work / f"shot-{i + 1:02}"
        still = shot / "art.jpg"
        clip = shot / f"{engine}.sync.mp4"
        audio = shot / "voice.wav"
        if abs(duration(audio) - frames[i] / 30) > 0.01:
            raise ProductionError(
                "The recorded line no longer matches its shot timing."
            )
        bind_sync(clip, still, audio)
        if not clip.exists():
            # Use the original provider URL to avoid transcoding before lip sync.
            # fal_result resumes from the saved receipt if either request is interrupted.
            source = fal_result(
                MODELS[engine],
                payload(engine, plan["scenes"][i], still, frames[i] / 30),
                shot / f"{engine}.receipt.json",
                "video",
                guard,
            )
            guard()
            update(f"Matching {NAMES[engine]} shot {i + 1} to the recorded voice")
            url = fal_result(
                SYNC_VIDEO,
                {
                    "video_url": source,
                    "audio_url": media_uri(audio, "audio/wav"),
                    "sync_mode": "cut_off",
                },
                clip.with_suffix(".receipt.json"),
                "video",
                guard,
            )
            guard()
            download_media(url, clip)
        verify_sync_timing(clip, frames[i] / 30)
        with lock:
            count += 1
            update(f"Lip sync · {count} of 6 shots complete")

    update("Animating matched shots in Gemini Omni Flash and Veo")
    parallel([(i, engine) for i in range(3) for engine in MODELS], animate, check)
    for engine, label in NAMES.items():
        update(f"Finishing {label} with the shared narration")
        finish(work, engine, frames, folder)
    update("Putting both versions side by side")
    paired(folder)
