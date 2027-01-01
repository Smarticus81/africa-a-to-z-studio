"""One private producer workspace. Persist conversations, render receipts and outputs."""

import json
import os
import time
import uuid

from .providers import ProductionError


def ident():
    return uuid.uuid4().hex


def init(store):
    with store.connect() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS films (
            id TEXT PRIMARY KEY, brief TEXT NOT NULL DEFAULT '', voice TEXT NOT NULL DEFAULT 'default',
            messages TEXT NOT NULL DEFAULT '[]', created REAL NOT NULL, version INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS productions (
            id TEXT PRIMARY KEY, film TEXT NOT NULL, brief TEXT NOT NULL, voice TEXT NOT NULL,
            state TEXT NOT NULL, step TEXT NOT NULL, error TEXT, created REAL NOT NULL);
        CREATE UNIQUE INDEX IF NOT EXISTS one_active_film ON productions(film) WHERE state IN ('queued','working');
        CREATE TABLE IF NOT EXISTS narrators (
            id TEXT PRIMARY KEY, name TEXT NOT NULL, provider_id TEXT NOT NULL, consent_at REAL NOT NULL,
            verification INTEGER NOT NULL);
        """)
    (store.directory / "productions").mkdir(exist_ok=True)


def conversation(db, film):
    row = db.execute("SELECT * FROM films WHERE id=?", (film,)).fetchone()
    if row is None:
        raise KeyError("Film not found.")
    return dict(row)


def state(store, film):
    with store.connect() as db:
        row = conversation(db, film)
        row["messages"] = json.loads(row["messages"])
        runs = db.execute(
            "SELECT id,state,step,error FROM productions WHERE film=? ORDER BY created DESC",
            (film,),
        )
        row["runs"] = [dict(r) for r in runs]
        for run in row["runs"]:
            path = store.directory / "productions" / run["id"]
            run["outputs"] = [
                f
                for f in ("short.mp4", "short.vtt", "episode.mp4", "episode.vtt")
                if (path / f).exists() and (path / (f.split(".")[0] + ".mp4")).exists()
            ]
    return row


def log_turn(db, row, user, reply, brief, voice):
    messages = json.loads(row["messages"])
    messages.extend(
        [{"role": "user", "text": user}, {"role": "assistant", "text": reply}]
    )
    result = db.execute(
        "UPDATE films SET messages=?,brief=?,voice=?,version=version+1 WHERE id=? AND version=?",
        (json.dumps(messages), brief, voice, row["id"], row["version"]),
    )
    if not result.rowcount:
        raise ProductionError(
            "Another edit arrived. Refresh the conversation and try again."
        )


def begin(db, row, brief, voice):
    if not brief.strip():
        raise ProductionError("Paste the script first so I have a story to produce.")
    active = db.execute(
        "SELECT id FROM productions WHERE film=? AND state IN ('queued','working')",
        (row["id"],),
    ).fetchone()
    if active:
        return "Your production is already running. Its progress appears below."
    db.execute(
        "INSERT INTO productions VALUES (?,?,?,?,?,?,NULL,?)",
        (
            ident(),
            row["id"],
            brief,
            voice,
            "queued",
            "Preparing the vertical preview",
            time.time(),
        ),
    )
    return "I’m producing the vertical preview first, then the full episode. You can close this page and come back."


def voice_id(store, choice):
    if choice in {"default", "warm"}:
        return (
            os.getenv("STUDIO_DEFAULT_VOICE_ID", "JBFqnCBsd6RMkjVDRZzb")
            if choice == "default"
            else os.getenv("STUDIO_WARM_VOICE_ID", "EXAVITQu4vr4xnSDxMaL")
        )
    with store.connect() as db:
        row = db.execute(
            "SELECT provider_id,verification FROM narrators WHERE id=?", (choice,)
        ).fetchone()
    if row is None or row["verification"]:
        raise ProductionError(
            "Choose a ready voice. This voice may need verification in ElevenLabs."
        )
    return row["provider_id"]


def change_run(db, film, action, requested_job=None):
    """Allow chat and controls to operate on the same durable job."""
    if requested_job:
        row = db.execute(
            "SELECT id,state FROM productions WHERE id=? AND film=?",
            (requested_job, film),
        ).fetchone()
    else:
        row = db.execute(
            "SELECT id,state FROM productions WHERE film=? ORDER BY created DESC LIMIT 1",
            (film,),
        ).fetchone()
    if not row:
        return "There is no production to change yet."
    if action == "pause":
        if row["state"] not in {"queued", "working"}:
            return "This production is already stopped."
        db.execute(
            "UPDATE productions SET state='paused',step='Paused by producer',error=NULL WHERE id=?",
            (row["id"],),
        )
        return "I paused the production. Any provider request already submitted may finish and incur a charge."
    if row["state"] != "paused":
        return "Only a paused production can be resumed."
    if db.execute(
        "SELECT 1 FROM productions WHERE film=? AND state IN ('queued','working')",
        (film,),
    ).fetchone():
        return "Another production for this film is running."
    db.execute(
        "UPDATE productions SET state='queued',step='Resuming production',error=NULL WHERE id=?",
        (row["id"],),
    )
    return "I’m resuming from the saved scenes."
