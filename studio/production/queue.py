"""One private producer workspace. Persist conversations, render receipts and outputs."""

import hashlib
import json
import re
import time
import uuid

from .providers import ProductionError, json_file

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
        CREATE TABLE IF NOT EXISTS art_jobs (
            job TEXT PRIMARY KEY REFERENCES productions(id), source TEXT NOT NULL
            CHECK (source IN ('midjourney','fal')));
        CREATE TABLE IF NOT EXISTS scene_comparisons (
            job TEXT PRIMARY KEY REFERENCES productions(id));
        CREATE TABLE IF NOT EXISTS portraits (
            digest TEXT PRIMARY KEY, jpeg BLOB NOT NULL);
        CREATE TABLE IF NOT EXISTS film_openings (
            film TEXT PRIMARY KEY REFERENCES films(id), digest TEXT NOT NULL REFERENCES portraits(digest));
        CREATE TABLE IF NOT EXISTS job_openings (
            job TEXT PRIMARY KEY REFERENCES productions(id), digest TEXT NOT NULL REFERENCES portraits(digest));
        CREATE TABLE IF NOT EXISTS line_tests (
            job TEXT PRIMARY KEY REFERENCES productions(id), recording TEXT NOT NULL REFERENCES scene_comparisons(job));
        """)
        # Old jobs used an unreviewed voice and automatically rendered both
        # cuts. Retain their downloads but never pick up that work on restart.
        db.execute(
            "UPDATE productions SET state='archived',step='Earlier production',"
            "error='Choose an African narrator and generate a fresh animated preview.' "
            "WHERE state IN ('queued','working','paused','awaiting_approval','sync_rejected','sync_review') "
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


def set_opening(db, film, version, jpeg):
    row = conversation(db, film)
    if version != row["version"]:
        raise ProductionError(
            "The film has changed. Refresh before changing the opening frame."
        )
    if db.execute(
        "SELECT 1 FROM productions WHERE film=? AND state IN ('queued','working')",
        (film,),
    ).fetchone():
        raise ProductionError("Wait for the active render to finish or pause it first.")
    db.execute("DELETE FROM film_openings WHERE film=?", (film,))
    if jpeg:
        key = hashlib.sha256(jpeg).hexdigest()
        db.execute("INSERT OR IGNORE INTO portraits VALUES (?,?)", (key, jpeg))
        db.execute("INSERT INTO film_openings VALUES (?,?)", (film, key))
    db.execute(
        "DELETE FROM portraits WHERE digest NOT IN (SELECT digest FROM film_openings UNION SELECT digest FROM job_openings)"
    )
    db.execute("UPDATE films SET version=version+1 WHERE id=?", (film,))


def first_recording(root, job):
    return root / job / "test" / "edit-0" / "shot-01" / "voice.wav"


def preview_scenes(folder):
    manifest = folder / "short" / "active.json"
    if (folder / "test" / "active.json").is_file():
        manifest = folder / "test" / "active.json"
    if not manifest.is_file():
        # Earlier finished previews have an edit plan and no QA manifest.
        # Only show shots from the edit that matches the delivered preview.
        history = folder / "preview-plan.json"
        if history.is_file() and (folder / "short.mp4").is_file():
            plan = history.read_bytes()
            for n in range(3):
                work = folder / "short" / f"edit-{n}"
                script = work / "script.json"
                if script.is_file() and script.read_bytes() == plan:
                    return [
                        work / f"shot-{i:02}"
                        for i in range(1, 1 + min(4, len(json.loads(plan)["scenes"])))
                    ]
        return []
    active = json.loads(manifest.read_text())
    if not re.fullmatch(r"edit-[012]", active["edit"]) or not 1 <= active["count"] <= 4:
        return []
    work = manifest.parent / active["edit"]
    return [work / f"shot-{index:02}" for index in range(1, active["count"] + 1)]


def state(store, film):
    with store.connect() as db:
        row = conversation(db, film)
        row["messages"] = json.loads(row["messages"])
        opening = db.execute(
            "SELECT digest FROM film_openings WHERE film=?", (film,)
        ).fetchone()
        row["opening"] = opening[0] if opening else None
        runs = db.execute(
            "SELECT p.id,p.created,p.state,p.step,p.error,p.voice,r.preview_sha256,r.approved_at,"
            "a.source AS art_source, c.job IS NOT NULL AS comparison, "
            "(p.brief=f.brief AND p.voice=f.voice AND o.digest IS ?) AS current, "
            "t.job IS NOT NULL AS line_test, (p.brief=f.brief) AS same_script "
            "FROM productions p JOIN films f ON f.id=p.film LEFT JOIN production_reviews r ON r.job=p.id "
            "LEFT JOIN art_jobs a ON a.job=p.id "
            "LEFT JOIN scene_comparisons c ON c.job=p.id "
            "LEFT JOIN job_openings o ON o.job=p.id LEFT JOIN line_tests t ON t.job=p.id "
            "WHERE p.film=? ORDER BY p.created DESC",
            (row["opening"], film),
        )
        row["runs"] = [dict(r) for r in runs]
        for run in row["runs"]:
            path = store.directory / "productions" / run["id"]
            run["recorded"] = bool(
                run["comparison"]
                and run["same_script"]
                and run["state"] == "ready"
                and first_recording(path.parent, run["id"]).is_file()
            )
            run["scenes"] = [
                {
                    "index": n,
                    "status": "checking"
                    if not (shot / "art.jpg").is_file()
                    else "ready"
                    if (shot / "segment.mp4").is_file()
                    else "passed",
                }
                for n, shot in enumerate(preview_scenes(path), 1)
            ]
            run["outputs"] = [
                f
                for f in ("short.mp4", "short.vtt", "episode.mp4", "episode.vtt")
                if (path / f).exists() and (path / (f.split(".")[0] + ".mp4")).exists()
            ]
            if run["comparison"]:
                run["outputs"] = [
                    f
                    for f in ("omni.mp4", "veo.mp4", "comparison.mp4")
                    if (path / f).is_file()
                ]
            if run["line_test"]:
                run["outputs"] = (
                    ["lip-test.mp4"] if (path / "lip-test.mp4").is_file() else []
                )
    return row


def log_turn(db, row, user, reply, brief, voice, *, intent="chat"):
    messages = json.loads(row["messages"])
    messages.extend(
        [
            {"role": "user", "text": user, "intent": intent},
            {"role": "assistant", "text": reply},
        ]
    )
    result = db.execute(
        "UPDATE films SET messages=?,brief=?,voice=?,version=version+1 WHERE id=? AND version=?",
        (json.dumps(messages), brief, voice, row["id"], row["version"]),
    )
    if not result.rowcount:
        raise ProductionError(
            "Another edit arrived. Refresh the conversation and try again."
        )


def begin(
    db,
    row,
    brief,
    voice,
    *,
    regenerate=False,
    source="midjourney",
    comparison=False,
    recording=None,
):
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
        and not comparison
        and not recording
        and db.execute(
            "SELECT 1 FROM productions p LEFT JOIN job_openings o ON o.job=p.id "
            "WHERE film=? AND state='awaiting_approval' AND brief=? AND voice=? "
            "AND o.digest IS (SELECT digest FROM film_openings WHERE film=p.film)",
            (row["id"], brief, voice),
        ).fetchone()
    ):
        return "Review the preview below. Click Approve preview & make episode to start the full video, or Generate new preview for another take."
    provider_id = resolve_voice(db, voice)
    if recording:
        if not db.execute(
            "SELECT 1 FROM productions p JOIN scene_comparisons c ON c.job=p.id "
            "JOIN production_reviews r ON r.job=p.id JOIN film_openings o ON o.film=p.film "
            "WHERE p.id=? AND p.film=? AND p.state='ready' AND p.brief=? AND p.voice=? AND r.provider_id=?",
            (recording, row["id"], brief, voice, provider_id),
        ).fetchone():
            raise ProductionError(
                "Save an opening frame and choose the narrator of the completed comparison first."
            )
    elif not comparison:
        db.execute(
            "UPDATE productions SET state='superseded',step='Earlier preview' "
            "WHERE film=? AND state IN ('awaiting_approval','paused','sync_rejected','sync_review') "
            "AND id NOT IN (SELECT job FROM scene_comparisons)",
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
            "Preparing a first-line lip sync test"
            if recording
            else "Preparing the Scene 1 comparison"
            if comparison
            else "Preparing the vertical preview",
            time.time(),
        ),
    )
    db.execute(
        "INSERT INTO production_reviews(job,provider_id) VALUES (?,?)",
        (job, provider_id),
    )
    pinned = db.execute(
        "INSERT INTO job_openings SELECT ?,digest FROM film_openings WHERE film=?",
        (job, row["id"]),
    ).rowcount
    if recording:
        db.execute("INSERT INTO line_tests VALUES (?,?)", (job, recording))
        return (
            "I’ll animate the saved face with the existing first line and stop there."
        )
    db.execute("INSERT INTO art_jobs VALUES (?,?)", (job, source))
    if comparison:
        db.execute("INSERT INTO scene_comparisons VALUES (?)", (job,))
        return "I’ll compare Scene 1 with the same images and voice. You can watch both versions in Videos. This test stops after Scene 1."
    service = "Midjourney" if source == "midjourney" else "Nano Banana Pro"
    opening = "your saved opening frame" if pinned else f"Scene 1 from {service}"
    return f"I’ll check {opening} first. Each scene appears in Videos as it’s ready. I’ll wait for your approval before making the episode."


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
        if not db.execute("SELECT 1 FROM art_jobs WHERE job=?", (job,)).fetchone():
            raise ProductionError(
                "This preview predates the artwork checks. Generate a new preview before approving."
            )
        film = conversation(db, row["film"])
        if not db.execute(
            "SELECT (SELECT digest FROM film_openings WHERE film=?) IS (SELECT digest FROM job_openings WHERE job=?)",
            (row["film"], job),
        ).fetchone()[0]:
            raise ProductionError(
                "The opening frame changed. Generate a new preview before approving."
            )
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
    if row["state"] == "sync_rejected":
        return "That lip sync request was rejected. Open Videos and choose Retry lip sync to use provider credits for a new attempt."
    if row["state"] == "sync_review":
        return "Open Videos to review the lip sync issue before making a new take."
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


def unfinished_sync_receipts(folder):
    """Only Sync 3 receipts, never an original motion clip or interpolation."""
    line = folder / "line.receipt.json"
    if line.is_file() and not (folder / "line.mp4").exists():
        yield line
    for cut in ("short", "episode"):
        for receipt in sorted(
            (folder / cut).glob("edit-*/shot-*/performance.receipt.json")
        ):
            if not any(
                (receipt.parent / f"performance.{suffix}").exists()
                for suffix in ("mp4", "interpolation.json")
            ):
                yield receipt
    for receipt in sorted((folder / "test").glob("edit-*/shot-*/*.sync.receipt.json")):
        if not receipt.with_name(
            receipt.name.removesuffix(".receipt.json") + ".mp4"
        ).exists():
            yield receipt


def retry_sync(store, job):
    """Only the explicit credit-using control can retire rejected receipts."""
    with store.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT p.film, p.voice, r.provider_id FROM productions p "
            "JOIN films f ON f.id=p.film JOIN production_reviews r ON r.job=p.id "
            "LEFT JOIN job_openings o ON o.job=p.id LEFT JOIN film_openings a ON a.film=p.film "
            "WHERE p.id=? AND p.state='sync_rejected' AND p.brief=f.brief "
            "AND p.voice=f.voice AND o.digest IS a.digest",
            (job,),
        ).fetchone()
        if not row or resolve_voice(db, row["voice"]) != row["provider_id"]:
            raise ProductionError(
                "Refresh Videos and choose a matching version to retry."
            )
        if db.execute(
            "SELECT 1 FROM productions WHERE film=? AND state IN ('queued','working')",
            (row["film"],),
        ).fetchone():
            raise ProductionError("Another production for this film is running.")
        rejected = []
        for path in unfinished_sync_receipts(store.directory / "productions" / job):
            rejection = json_file(path).get("rejection")
            if rejection:
                if rejection["reason"] not in {"media_delivery", "billing"}:
                    raise ProductionError(rejection["message"])
                rejected.append(path)
        for path in rejected:
            path.rename(path.with_suffix(f".rejected-{ident()}.json"))
        # An HTTP 422 at submission has no receipt. All other receipts stay
        # in place and are polled as usual. Never alter the approval record.
        db.execute(
            "UPDATE productions SET state='queued',step='Retrying lip sync',error=NULL WHERE id=?",
            (job,),
        )
