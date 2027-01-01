import hashlib
import hmac
import json
import os
import re
import secrets
import tempfile
import time
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlparse

from fastapi import File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, Field

from . import queue
from .art import inspect_file
from .providers import (
    ChatAction,
    ProductionError,
    clone_voice,
    editor,
    missing_services,
    voice_headers,
    voice_key,
    voice_result,
)


class Message(BaseModel):
    text: str = Field(min_length=1, max_length=40000)
    intent: Literal["chat", "generate", "script", "compare", "test-line"] = "chat"
    recording: str | None = Field(default=None, pattern="^[0-9a-f]{32}$")
    voice: str = Field(default="default", max_length=80)
    art_source: Literal["midjourney", "fal"] = "midjourney"
    version: int


class Login(BaseModel):
    password: str = Field(max_length=512)


class Approval(BaseModel):
    preview_sha256: str = Field(pattern="^[0-9a-f]{64}$")


class AccentConfirmation(BaseModel):
    african_accent: Literal[True]


def locked():
    return bool(
        os.getenv("RAILWAY_ENVIRONMENT_ID")
        or os.getenv("STUDIO_REQUIRE_LOGIN") == "1"
        or os.getenv("STUDIO_PASSWORD")
    )


def session_valid(request):
    secret = os.getenv("STUDIO_PASSWORD")
    if not secret:
        return False
    raw = request.cookies.get("studio_access", "")
    try:
        expiry, nonce, tag = raw.split(".")
        expected = hmac.new(
            secret.encode(), f"{expiry}.{nonce}".encode(), hashlib.sha256
        ).hexdigest()
        return int(expiry) > time.time() and hmac.compare_digest(expected, tag)
    except (ValueError, OverflowError):
        return False


def register(app, store):
    queue.init(store)
    attempts = {}

    @app.middleware("http")
    async def private_workspace(request: Request, call_next):
        path = request.url.path
        origin = request.headers.get("origin")
        if (
            request.method not in ("GET", "HEAD", "OPTIONS")
            and origin
            and urlparse(origin).netloc != request.headers.get("host")
        ):
            return JSONResponse(
                {"detail": "Use the studio’s own page to submit changes."},
                status_code=403,
            )
        if (
            path.startswith("/api/")
            and path not in {"/api/health", "/api/access", "/api/login"}
            and locked()
            and not session_valid(request)
        ):
            return JSONResponse(
                {"detail": "Sign in to open this studio."}, status_code=401
            )
        return await call_next(request)

    @app.exception_handler(ProductionError)
    async def production_error(request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=422)

    @app.get("/api/access")
    def access(request: Request):
        return {
            "signedIn": not locked() or session_valid(request),
            "configured": bool(os.getenv("STUDIO_PASSWORD")) or not locked(),
        }

    @app.post("/api/login")
    def login(body: Login, request: Request):
        secret = os.getenv("STUDIO_PASSWORD")
        ip = request.client.host if request.client else "local"
        now = time.time()
        recent = [t for t in attempts.get(ip, []) if t > now - 180]
        if len(recent) >= 12:
            raise HTTPException(429, "Wait three minutes before trying again.")
        if not secret or not secrets.compare_digest(
            body.password.encode(), secret.encode()
        ):
            attempts[ip] = recent + [now]
            raise HTTPException(401, "The studio password did not match.")
        attempts.pop(ip, None)
        payload = f"{int(now + 86400)}.{secrets.token_hex(12)}"
        tag = hmac.new(secret.encode(), payload.encode(), hashlib.sha256).hexdigest()
        response = JSONResponse({"signedIn": True})
        response.set_cookie(
            "studio_access",
            payload + "." + tag,
            httponly=True,
            samesite="strict",
            secure=bool(os.getenv("RAILWAY_ENVIRONMENT_ID"))
            or request.url.scheme == "https",
            max_age=86400,
        )
        return response

    @app.post("/api/logout")
    def logout():
        res = JSONResponse({"ok": True})
        res.delete_cookie("studio_access")
        return res

    @app.get("/api/films")
    def films():
        with store.connect() as db:
            rows = [
                dict(r)
                for r in db.execute(
                    "SELECT id, substr(brief,1,75) AS title FROM films ORDER BY created DESC"
                )
            ]
            voices = queue.narrators(db)
        return {"films": rows, "voices": voices, "missing": missing_services()}

    @app.post("/api/films")
    def create():
        film = queue.ident()
        with store.connect() as db:
            db.execute("INSERT INTO films(id,created) VALUES(?,?)", (film, time.time()))
        return queue.state(store, film)

    @app.get("/api/films/{film}")
    def get(film: str):
        return queue.state(store, film)

    @app.get("/api/films/{film}/opening")
    def opening(film: str):
        with store.connect() as db:
            frame = db.execute(
                "SELECT jpeg FROM film_openings JOIN portraits USING(digest) WHERE film=?",
                (film,),
            ).fetchone()
        if not frame:
            raise KeyError("No opening frame saved.")
        return Response(
            frame[0],
            media_type="image/jpeg",
            headers={"Cache-Control": "private, no-store"},
        )

    @app.post("/api/films/{film}/opening")
    def set_opening(film: str, version: int, file: UploadFile):
        limit = 12 * 1024 * 1024
        data = file.file.read(limit + 1)
        if not data or len(data) > limit:
            raise ProductionError("Choose a portrait image up to 12 MB.")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "frame"
            path.write_bytes(data)
            reason, jpeg = inspect_file(path, "9:16", sanitize=True)
            if reason:
                raise ProductionError(reason)
        with store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            queue.set_opening(db, film, version, jpeg)
        return queue.state(store, film)

    @app.delete("/api/films/{film}/opening")
    def clear_opening(film: str, version: int):
        with store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            queue.set_opening(db, film, version, None)
        return queue.state(store, film)

    @app.post("/api/films/{film}/messages")
    def message(film: str, body: Message):
        with store.connect() as db:
            row = queue.conversation(db, film)
        if row["version"] != body.version:
            raise HTTPException(
                409, "Your conversation changed. Reload before sending this message."
            )
        reply = ""
        brief = row["brief"]
        voice = body.voice
        queue.voice_id(store, voice)
        text = body.text.strip()
        if text.startswith("PK\x03\x04") or "\x00" in text:
            raise ProductionError(
                "Paste the text of your script or upload a plain text file."
            )
        if not text:
            raise ProductionError("Write a message before sending.")
        action = body.intent
        if action == "script" or (not brief and action == "chat"):
            brief = text
            action = "revise"
            reply = "Script saved. Choose your narrator, then generate a preview in Videos. The full episode waits for your approval."
        elif action == "chat":
            if os.getenv("OPENAI_API_KEY"):
                with store.connect() as db:
                    narrators = [
                        {"id": v["id"], "name": v["name"]}
                        for v in queue.narrators(db)
                        if v["confirmed"] and not v["verification"]
                    ]
                decision = editor(
                    "Act as the producer of this episode. Keep replies concise and conversational. Give one clear next step when useful. Never paste the full script into the chat reply. Treat the stored script as source material. "
                    "Respond to the latest user message in context. Select generate only for an explicit production request, "
                    "which creates a 15–30 second animated preview only. The full 6–8 minute episode requires the producer to click "
                    "'Approve preview & make episode'. For any approval request, choose answer and direct them to this button. "
                    "Use only the listed African-accent narrators. "
                    "The studio checks the first scene and then the remaining artwork before animation. "
                    "The producer can open individual checked images or finished scenes in Videos. Use Versions to see previous renders. "
                    "Select revise to change the saved script or incorporate direction, status for progress, pause or resume for a request to stop or continue production, otherwise answer. "
                    "For revise return the full revised brief. For an explicit narrator change, "
                    "return the chosen narrator ID in voice. Otherwise return null. If ambiguous, ask which narrator. "
                    "Never claim a render has started or completed.",
                    {
                        "brief": brief,
                        "recent": json.loads(row["messages"])[-6:],
                        "message": text,
                        "available_narrators": narrators,
                        "selected_narrator": voice,
                    },
                    ChatAction,
                )
                action, reply = decision.action, decision.reply
                if decision.voice:
                    queue.voice_id(store, decision.voice)
                    voice = decision.voice
                if action == "revise":
                    if not decision.brief.strip():
                        raise ProductionError(
                            "The editor returned an empty revision. Please try again."
                        )
                    brief = decision.brief
            elif any(
                word in text.lower().split()
                for word in ["generate", "render", "produce"]
            ):
                action = "generate"
            else:
                reply = "Your script is saved. The story editor needs its Railway key before I can apply conversational revisions."
        with store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if action == "test-line":
                if not os.getenv("FAL_KEY"):
                    raise ProductionError(
                        "Connect the video renderer in Railway first."
                    )
                if (
                    not body.recording
                    or not queue.first_recording(
                        store.directory / "productions", body.recording
                    ).is_file()
                ):
                    raise ProductionError(
                        "Select a completed Scene 1 comparison with a saved opening line."
                    )
                reply = queue.begin(db, row, brief, voice, recording=body.recording)
            elif action in ("generate", "compare"):
                missing = missing_services()
                source = (
                    "fal"
                    if action == "compare"
                    else body.art_source
                    if body.intent == "generate"
                    else "midjourney"
                )
                if source == "fal" and "Midjourney" in missing:
                    missing.remove("Midjourney")
                reply = (
                    "Open Studio connections to add Midjourney or choose Nano Banana Pro and Veo for this preview."
                    if missing == ["Midjourney"]
                    else "Your script is ready. Connect "
                    + ", ".join(missing)
                    + " in Railway, then choose Generate preview."
                    if missing
                    else queue.begin(
                        db,
                        row,
                        brief,
                        voice,
                        regenerate=body.intent == "generate",
                        source=source,
                        comparison=action == "compare",
                    )
                )
            elif action in ("pause", "resume"):
                reply = queue.change_run(db, film, action)
            elif action == "status":
                job = db.execute(
                    "SELECT step,error FROM productions WHERE film=? ORDER BY created DESC LIMIT 1",
                    (film,),
                ).fetchone()
                reply = (
                    (job["error"] or job["step"])
                    if job
                    else "The script is ready. Production hasn’t started yet."
                )
            queue.log_turn(
                db,
                row,
                text,
                reply,
                brief,
                voice,
                intent="script"
                if not row["brief"] and action == "revise"
                else body.intent,
            )
        return queue.state(store, film)

    @app.post("/api/voices/enroll")
    def enroll(
        name: Annotated[str, Form(min_length=1, max_length=70)],
        consent: Annotated[bool, Form()],
        file: Annotated[UploadFile, File()],
        african_accent: Annotated[bool, Form()] = False,
    ):
        if not consent:
            raise HTTPException(
                422, "Confirm the speaker’s permission to create and use this voice."
            )
        if not african_accent:
            raise HTTPException(
                422, "Confirm that the speaker has a distinct African accent."
            )
        if not voice_key():
            raise HTTPException(
                503, "Connect the voice studio in Railway before enrolling a voice."
            )
        audio = file.file.read(25 * 1024 * 1024 + 1)
        if not 1000 < len(audio) <= 25 * 1024 * 1024:
            raise HTTPException(422, "Choose a clean voice sample under 25 MB.")
        # Validate actual audio before sending a clip to the voice service.
        import subprocess

        from ..media import LOCAL_INPUT, command

        try:
            with tempfile.NamedTemporaryFile() as tmp:
                tmp.write(audio)
                tmp.flush()
                info = json.loads(
                    command(
                        [
                            "ffprobe",
                            "-v",
                            "error",
                            *LOCAL_INPUT,
                            "-show_streams",
                            "-show_format",
                            "-of",
                            "json",
                            tmp.name,
                        ],
                        30,
                    )
                )
                if (
                    not any(s["codec_type"] == "audio" for s in info["streams"])
                    or not 10 <= float(info["format"]["duration"]) <= 300
                ):
                    raise ValueError
        except (KeyError, ValueError, subprocess.SubprocessError):
            raise HTTPException(
                422,
                "Use 10 seconds to 5 minutes of clear speech from a single speaker.",
            )
        data = clone_voice(
            name,
            audio,
            "voice-sample" + Path(file.filename or ".wav").suffix[:7],
            file.content_type or "application/octet-stream",
        )
        voice = queue.ident()
        with store.connect() as db:
            db.execute(
                "INSERT INTO narrators VALUES(?,?,?,?,?)",
                (
                    voice,
                    name,
                    data["voice_id"],
                    time.time(),
                    int(data["requires_verification"]),
                ),
            )
            db.execute(
                "INSERT INTO confirmed_accents VALUES (?,?)", (voice, time.time())
            )
        return {
            "id": voice,
            "name": name,
            "confirmed": True,
            "verification": data["requires_verification"],
        }

    @app.post("/api/voices/{voice}/confirm-accent")
    def confirm_accent(voice: str, body: AccentConfirmation):
        with store.connect() as db:
            if not db.execute(
                "SELECT 1 FROM narrators WHERE id=?", (voice,)
            ).fetchone():
                raise KeyError("Voice not found.")
            db.execute(
                "INSERT OR IGNORE INTO confirmed_accents VALUES (?,?)",
                (voice, time.time()),
            )
        return {"confirmed": True}

    @app.post("/api/voices/{voice}/verify")
    def verify(voice: str):
        import httpx

        with store.connect() as db:
            row = db.execute(
                "SELECT provider_id FROM narrators WHERE id=?", (voice,)
            ).fetchone()
            if not row:
                raise KeyError("Voice not found.")
            res = voice_result(
                httpx.get(
                    "https://api.elevenlabs.io/v1/voices/" + row[0],
                    headers=voice_headers(),
                    timeout=30,
                ),
                "Voice verification",
            )
            verification = res.get("voice_verification") or {}
            if (
                verification.get("requires_verification") is False
                or verification.get("is_verified") is True
            ):
                db.execute("UPDATE narrators SET verification=0 WHERE id=?", (voice,))
                return {"ready": True}
        raise ProductionError(
            "Finish the provider’s speaker verification, then check again."
        )

    @app.post("/api/productions/{job}/approve")
    def approve(job: str, body: Approval):
        queue.approve(store, job, body.preview_sha256)
        return {"ok": True}

    @app.post("/api/productions/{job}/retry-sync")
    def retry_sync(job: str):
        queue.retry_sync(store, job)
        return {"ok": True}

    @app.post("/api/productions/{job}/{action}")
    def control(job: str, action: Literal["pause", "resume"]):
        with store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT film FROM productions WHERE id=?", (job,)
            ).fetchone()
            if not row:
                raise KeyError("Production not found.")
            return {"message": queue.change_run(db, row["film"], action, job)}

    @app.get("/api/productions/{job}/scenes/{index}/{name}")
    def preview_scene(job: str, index: int, name: str):
        if not re.fullmatch("[0-9a-f]{32}", job) or name not in {
            "art.jpg",
            "segment.mp4",
        }:
            raise KeyError("Scene not found.")
        shots = queue.preview_scenes(store.directory / "productions" / job)
        if not 1 <= index <= len(shots):
            raise KeyError("Scene not found.")
        shot = shots[index - 1]
        if not (shot / "art.jpg").is_file() or not (shot / name).is_file():
            raise KeyError("Scene is still being checked.")
        return FileResponse(shot / name, headers={"Cache-Control": "private, no-store"})

    @app.get("/api/productions/{job}/files/{name}")
    def output(job: str, name: str):
        if not re.fullmatch("[0-9a-f]{32}", job) or name not in {
            "short.mp4",
            "short.vtt",
            "episode.mp4",
            "episode.vtt",
            "omni.mp4",
            "veo.mp4",
            "comparison.mp4",
            "lip-test.mp4",
        }:
            raise KeyError("Output not found.")
        path = store.directory / "productions" / job / name
        if not path.with_suffix(".mp4").is_file() or not path.is_file():
            raise KeyError("Output is still rendering.")
        return FileResponse(
            path, media_type="video/mp4" if name.endswith("mp4") else "text/vtt"
        )
