"""One private producer workspace. Persist conversations, render receipts and outputs."""

import hashlib
import json
import time
import uuid

from .providers import ProductionError

# Curated from ElevenLabs' African accent collection. The saved choice is also
# resolved to a fixed provider ID for each production, including its full cut.
NARRATORS = {
    "default": ("Sekou · African storyteller", "3CXhjuOwoUO854fMNdkd"),
    "warm": ("Thandi · South African", "BcpjRWrYhDBHmOnetmBl"),
    "danny": ("Danny · African presenter", "zGYoZfz0DfQp20tGXUMu"),
}


def narrators(db):
    voices = [
        {"id": key, "name": name, "verification": 0, "confirmed": True}
        for key, (name, _) in NARRATORS.items()
    ]
    voices.extend(
        dict(r)
        for r in db.execute(
            "SELECT n.id,n.name,n.verification,a.voice IS NOT NULL AS confirmed "
            "FROM narrators n LEFT JOIN confirmed_accents a ON a.voice=n.id ORDER BY consent_at DESC"
        )
    )
    return voices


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
        CREATE TABLE IF NOT EXISTS confirmed_accents (
            voice TEXT PRIMARY KEY REFERENCES narrators(id), confirmed_at REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS production_reviews (
            job TEXT PRIMARY KEY REFERENCES productions(id), provider_id TEXT NOT NULL,
            preview_sha256 TEXT, approved_at REAL);
        """)
        # Old jobs used an unreviewed voice and automatically rendered both
        # cuts. Retain their downloads but never pick up that work on restart.
        db.execute(
            "UPDATE productions SET state='archived',step='Earlier production',"
            "error='Choose an African narrator and generate a fresh animated preview.' "
            "WHERE state IN ('queued','working','paused','awaiting_approval') "
            "AND NOT EXISTS (SELECT 1 FROM production_reviews WHERE job=productions.id)"
        )
        db.execute(
            "UPDATE films SET voice='default' WHERE voice NOT IN ('default','warm','danny') "
            "AND NOT EXISTS (SELECT 1 FROM confirmed_accents WHERE confirmed_accents.voice=films.voice)"
        )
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
            "SELECT p.id,p.state,p.step,p.error,p.voice,r.preview_sha256,r.approved_at,"
            "(p.brief=f.brief AND p.voice=f.voice) AS current "
            "FROM productions p JOIN films f ON f.id=p.film LEFT JOIN production_reviews r ON r.job=p.id "
            "WHERE p.film=? ORDER BY p.created DESC",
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


def begin(db, row, brief, voice, *, regenerate=False):
    if not brief.strip():
        raise ProductionError("Paste the script first so I have a story to produce.")
    active = db.execute(
        "SELECT id FROM productions WHERE film=? AND state IN ('queued','working')",
        (row["id"],),
    ).fetchone()
    if active:
        return "Your production is already running. Its progress appears below."
    if (
        not regenerate
        and db.execute(
            "SELECT 1 FROM productions WHERE film=? AND state='awaiting_approval' AND brief=? AND voice=?",
            (row["id"], brief, voice),
        ).fetchone()
    ):
        return "Review the preview below. Click Approve preview & make episode to start the full video, or Generate new preview for another take."
    provider_id = resolve_voice(db, voice)
    db.execute(
        "UPDATE productions SET state='superseded',step='Earlier preview' "
        "WHERE film=? AND state IN ('awaiting_approval','paused')",
        (row["id"],),
    )
    job = ident()
    db.execute(
        "INSERT INTO productions VALUES (?,?,?,?,?,?,NULL,?)",
        (
            job,
            row["id"],
            brief,
            voice,
            "queued",
            "Preparing the vertical preview",
            time.time(),
        ),
    )
    db.execute(
        "INSERT INTO production_reviews(job,provider_id) VALUES (?,?)",
        (job, provider_id),
    )
    return "I’m animating the vertical preview. I’ll wait for you to approve the voice, movement and lip-sync before making the full episode."


def resolve_voice(db, choice):
    if choice in NARRATORS:
        return NARRATORS[choice][1]
    row = db.execute(
        "SELECT provider_id,verification FROM narrators n JOIN confirmed_accents a ON a.voice=n.id WHERE n.id=?",
        (choice,),
    ).fetchone()
    if row is None or row["verification"]:
        raise ProductionError(
            "Choose an African narrator or confirm the clone’s accent and complete voice verification."
        )
    return row["provider_id"]


def voice_id(store, choice):
    with store.connect() as db:
        return resolve_voice(db, choice)


def preview_digest(folder):
    preview = folder / "short.mp4"
    if not preview.is_file() or not preview.stat().st_size:
        raise ProductionError("The preview is unavailable. Generate a fresh preview.")
    with preview.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def approve(store, job, digest):
    """The only path to a full render. Bind the producer's click to this exact preview."""
    with store.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT p.state,p.film,p.brief,p.voice,r.preview_sha256,r.approved_at,r.provider_id "
            "FROM productions p JOIN production_reviews r ON r.job=p.id WHERE p.id=?",
            (job,),
        ).fetchone()
        if not row or row["preview_sha256"] != digest:
            raise ProductionError("Review the latest preview before approving.")
        if row["approved_at"] is not None:
            return
        if row["state"] != "awaiting_approval":
            raise ProductionError(
                "Only a preview awaiting approval can start an episode."
            )
        film = conversation(db, row["film"])
        if film["brief"] != row["brief"] or film["voice"] != row["voice"]:
            raise ProductionError(
                "The script or narrator has changed. Generate a new preview first."
            )
        if resolve_voice(db, row["voice"]) != row["provider_id"]:
            raise ProductionError(
                "The narrator has changed. Generate a new preview first."
            )
        if preview_digest(store.directory / "productions" / job) != digest:
            raise ProductionError(
                "The preview file has changed. Generate a fresh preview."
            )
        db.execute(
            "UPDATE production_reviews SET approved_at=? WHERE job=?",
            (time.time(), job),
        )
        db.execute(
            "UPDATE productions SET state='queued',step='Preview approved · Preparing full episode',error=NULL WHERE id=?",
            (job,),
        )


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
    if row["state"] == "awaiting_approval":
        return "Watch the preview, then choose Approve preview & make episode to start the full video."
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
