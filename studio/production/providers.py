"""Server-side contracts for editorial decisions, timed speech and fal's queue."""

import base64
import json
import os
from typing import Literal
from urllib.parse import urlparse

import httpx
from pydantic import BaseModel, Field


class ProductionError(Exception):
    pass


class Scene(BaseModel):
    narration: str = Field(min_length=1, max_length=900)
    visual: str = Field(min_length=5, max_length=1500)
    framing: Literal["presenter", "cutaway"]


class FilmPlan(BaseModel):
    title: str = Field(min_length=1, max_length=160)
    presenter: str = Field(min_length=10, max_length=900)
    scenes: list[Scene] = Field(min_length=1, max_length=50)


class ChatAction(BaseModel):
    action: Literal["revise", "generate", "status", "pause", "resume", "answer"]
    reply: str = Field(min_length=1, max_length=1200)
    brief: str = Field(max_length=40000)
    voice: str | None = Field(default=None, max_length=80)


def missing_services():
    return [
        name
        for name, key in [
            ("story editor", "OPENAI_API_KEY"),
            ("voice studio", "ELEVENLABS_API_KEY"),
            ("video renderer", "FAL_KEY"),
        ]
        if not os.getenv(key)
    ]


def checked(response, label):
    if response.is_error:
        raise ProductionError(
            f"{label} returned HTTP {response.status_code}. Check the provider account, credits and configured model."
        )
    return response


def editor(instructions, material, schema):
    response = httpx.post(
        "https://api.openai.com/v1/chat/completions",
        headers={"Authorization": "Bearer " + os.environ["OPENAI_API_KEY"]},
        timeout=180,
        json={
            "model": os.getenv("STUDIO_EDITOR_MODEL", "gpt-6.3-astra"),
            "messages": [
                {
                    "role": "developer",
                    "content": instructions
                    + " Return one JSON object matching this schema: "
                    + json.dumps(schema.model_json_schema()),
                },
                {"role": "user", "content": json.dumps(material, ensure_ascii=False)},
            ],
            "response_format": {"type": "json_object"},
        },
    )
    content = checked(response, "Story editor").json()["choices"][0]["message"][
        "content"
    ]
    return schema.model_validate_json(content)


def plan_cut(script, short, feedback=None):
    goal = (
        "Make a self-contained 24 second vertical preview. Use 50–62 words in 2 or 3 scenes. End on a complete thought."
        if short
        else "Make a seven-minute episode. Use 980–1050 spoken words, in 30–40 scenes."
    )
    instruction = (
        "You are directing an original educational film. "
        + goal
        + " Respect the source language, facts and intent. Keep supplied dialogue and names where possible. "
        "Adapt pacing and add examples grounded in the supplied material. Never invent quotations or sources. "
        "Choose an original fictional adult presenter, describe their appearance and costume consistently. "
        "Alternate expressive single-presenter closeups with relevant action cutaways. Each scene has one speaking voice. "
        "Write pure spoken text in narration and concrete subject, light, location, composition and motion in visual. "
        "Favor centered compositions readable in the requested orientation. Avoid text overlays and background music."
    )
    return editor(
        instruction, {"script": script, "timing_feedback": feedback}, FilmPlan
    )


def voice_headers():
    return {"xi-api-key": os.environ["ELEVENLABS_API_KEY"]}


def clone_voice(name, audio, filename, mime):
    response = httpx.post(
        "https://api.elevenlabs.io/v1/voices/add",
        headers=voice_headers(),
        data={
            "name": name,
            "description": "Private Africa A to Z Studio narrator, enrolled with speaker permission.",
        },
        files={"files": (filename, audio, mime)},
        timeout=180,
    )
    return checked(response, "Voice enrollment").json()


def narrate(text, voice_id):
    res = httpx.post(
        f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}/with-timestamps",
        headers=voice_headers(),
        params={"output_format": "mp3_44100_128"},
        timeout=120,
        json={
            "text": text,
            "model_id": os.getenv("STUDIO_SPEECH_MODEL", "eleven_v4"),
            "voice_settings": {
                "stability": 0.5,
                "similarity_boost": 0.8,
                "use_speaker_boost": True,
            },
        },
    )
    data = checked(res, "Narration").json()
    alignment = data.get("alignment") or data.get("normalized_alignment")
    if not alignment or not alignment.get("characters"):
        raise ProductionError(
            "The speech provider did not return word timing. Retry this scene."
        )
    return base64.b64decode(data["audio_base64"], validate=True), alignment


def atomic_file(path, content):
    tmp = path.with_suffix(path.suffix + ".part")
    tmp.write_bytes(content)
    tmp.replace(path)


def save_json(path, data):
    atomic_file(path, json.dumps(data, ensure_ascii=False).encode())


def json_file(path):
    return json.loads(path.read_text())


def media_uri(path, mime):
    return "data:" + mime + ";base64," + base64.b64encode(path.read_bytes()).decode()


def queue_url(value):
    url = urlparse(value)
    if url.scheme != "https" or url.hostname != "queue.fal.run":
        raise ProductionError("The video provider returned an invalid queue address.")
    return value


def fal_asset(model, payload, output, kind, tick):
    """Persist the request receipt before polling. Restarting resumes the same paid request."""
    import time

    if output.exists():
        return
    receipt = output.with_suffix(".receipt.json")
    pending = output.with_suffix(".sending")
    headers = {"Authorization": "Key " + os.environ["FAL_KEY"]}
    if not receipt.exists():
        if pending.exists():
            raise ProductionError(
                "Video submission was interrupted before its receipt arrived. Check fal request history before starting a new production."
            )
        tick()
        pending.touch()
        res = httpx.post(
            "https://queue.fal.run/" + model, headers=headers, json=payload, timeout=120
        )
        if 400 <= res.status_code < 500:
            pending.unlink(missing_ok=True)
        data = checked(res, "Video submission").json()
        save_json(
            receipt,
            {
                "status": queue_url(data["status_url"]),
                "result": queue_url(data["response_url"]),
            },
        )
        pending.unlink(missing_ok=True)
    urls = json_file(receipt)
    for _ in range(720):
        tick()
        res = httpx.get(queue_url(urls["status"]), headers=headers, timeout=45)
        if res.status_code == 429 or res.status_code >= 500:
            time.sleep(5)
            continue
        status = checked(res, "Video queue").json()["status"]
        if status == "COMPLETED":
            break
        if status not in {"IN_QUEUE", "IN_PROGRESS"}:
            raise ProductionError(
                "The video provider stopped the scene. Check the provider job before retrying."
            )
        time.sleep(5)
    else:
        raise ProductionError(
            "The video provider is still working. Resume to check the same request."
        )
    result = checked(
        httpx.get(queue_url(urls["result"]), headers=headers, timeout=90),
        "Scene result",
    ).json()
    item = result["images"][0] if kind == "image" else result["video"]
    url = item["url"]
    if urlparse(url).scheme != "https":
        raise ProductionError("The video provider returned an invalid media address.")
    tmp = output.with_suffix(output.suffix + ".part")
    with (
        httpx.stream("GET", url, timeout=120, follow_redirects=True) as response,
        tmp.open("wb") as file,
    ):
        checked(response, "Media download")
        for chunk in response.iter_bytes():
            file.write(chunk)
    tmp.replace(output)
