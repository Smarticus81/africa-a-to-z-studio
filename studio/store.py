"""SQLite revisions, immutable source media, and durable render jobs."""
import json
import os
from pathlib import Path
import sqlite3
import time
import uuid

from .plan import parse, compile_plan

ROOT = Path(__file__).resolve().parent.parent


class Conflict(ValueError):
    pass


class Store:
    def __init__(self, directory=None):
        self.directory = Path(directory or os.environ.get('STUDIO_DATA', ROOT / 'data')).resolve()
        for name in ['', 'originals', 'assets', 'cache', 'renders', 'exports', 'snapshots']:
            (self.directory / name).mkdir(parents=True, exist_ok=True)
        self.database = self.directory / 'project.sqlite'
        with self.connect() as db:
            db.executescript('''
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS schema_version (version INTEGER PRIMARY KEY);
            INSERT OR IGNORE INTO schema_version VALUES (1);
            CREATE TABLE IF NOT EXISTS episodes (id TEXT PRIMARY KEY, latest TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS revisions (
                id TEXT PRIMARY KEY, episode_id TEXT NOT NULL, parent TEXT,
                source TEXT NOT NULL, selections TEXT NOT NULL, created REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS takes (
                id TEXT PRIMARY KEY, episode_id TEXT NOT NULL, line_id TEXT NOT NULL,
                dialogue_hash TEXT NOT NULL, filename TEXT NOT NULL, original_path TEXT NOT NULL,
                working_path TEXT, duration_samples INTEGER NOT NULL, sha256 TEXT NOT NULL,
                status TEXT NOT NULL, diagnostics TEXT NOT NULL, waveform TEXT NOT NULL, created REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY, episode_id TEXT NOT NULL, revision_id TEXT NOT NULL,
                status TEXT NOT NULL, progress REAL NOT NULL, snapshot TEXT NOT NULL,
                result TEXT, error TEXT, created REAL NOT NULL, heartbeat REAL, attempts INTEGER NOT NULL DEFAULT 0);
            ''')

    def connect(self):
        db = sqlite3.connect(self.database, timeout=20)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        return db

    def list_episodes(self):
        with self.connect() as db:
            rows = db.execute('SELECT r.* FROM episodes e JOIN revisions r ON r.id=e.latest ORDER BY r.created DESC').fetchall()
        return [{'id': r['episode_id'], 'revision': r['id'], 'title': parse(r['source'])['title']} for r in rows]

    def revision(self, episode_id, revision_id=None):
        with self.connect() as db:
            if not revision_id:
                e = db.execute('SELECT latest FROM episodes WHERE id=?', (episode_id,)).fetchone()
                if not e:
                    raise KeyError('Episode not found.')
                revision_id = e['latest']
            row = db.execute('SELECT * FROM revisions WHERE id=? AND episode_id=?', (revision_id, episode_id)).fetchone()
        if not row:
            raise KeyError('Revision not found.')
        return dict(row)

    def takes(self, episode_id):
        with self.connect() as db:
            rows = db.execute('SELECT * FROM takes WHERE episode_id=? ORDER BY created', (episode_id,)).fetchall()
        result = {}
        for row in rows:
            take = dict(row)
            take['waveform'] = json.loads(take['waveform'])
            take['diagnostics'] = json.loads(take['diagnostics'])
            for name in ['original_path','working_path']:
                if take[name]:
                    take[name] = str(self.directory / take[name])
            result[take['id']] = take
        return result

    def get(self, episode_id, revision_id=None):
        revision = self.revision(episode_id, revision_id)
        takes = self.takes(episode_id)
        plan = compile_plan(parse(revision['source']), json.loads(revision['selections']), takes)
        with self.connect() as db:
            history = [dict(r) for r in db.execute('SELECT id, parent, created FROM revisions WHERE episode_id=? ORDER BY created DESC', (episode_id,))]
        return {'id': episode_id, 'revision': revision['id'], 'source': revision['source'],
                'plan': plan, 'takes': list(takes.values()), 'history': history}

    def save(self, source, expected=None, selections=None):
        parsed = parse(source)
        episode_id = parsed['episodeId']
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            existing = db.execute('SELECT latest FROM episodes WHERE id=?', (episode_id,)).fetchone()
            latest = existing['latest'] if existing else None
            if latest != expected:
                raise Conflict('The project changed. Reload the current revision before applying this edit.')
            if selections is None:
                prior = self.revision(episode_id, latest) if latest else None
                old_selections = json.loads(prior['selections']) if prior else {}
                old_lines = {l['id']:l['dialogueHash'] for s in parse(prior['source'])['shots'] for l in s['lines']} if prior else {}
                selections = {l['id']:old_selections[l['id']] for s in parsed['shots'] for l in s['lines']
                              if l['id'] in old_selections and old_lines.get(l['id']) == l['dialogueHash']}
            compile_plan(parsed, selections, self.takes(episode_id))
            revision_id = 'rev_' + uuid.uuid4().hex[:16]
            db.execute('INSERT INTO revisions VALUES (?,?,?,?,?,?)', (revision_id, episode_id, latest, source, json.dumps(selections), time.time()))
            db.execute('INSERT INTO episodes VALUES (?,?) ON CONFLICT(id) DO UPDATE SET latest=excluded.latest', (episode_id, revision_id))
        return self.get(episode_id)

    def select(self, episode_id, line_id, expected, take_id, start=0, end=None):
        revision = self.revision(episode_id)
        if revision['id'] != expected:
            raise Conflict('The project changed. Reload before selecting a take.')
        parsed = parse(revision['source'])
        line = next((l for s in parsed['shots'] for l in s['lines'] if l['id'] == line_id), None)
        if not line:
            raise KeyError('Line not found.')
        selections = json.loads(revision['selections'])
        if take_id is None:
            selections.pop(line_id, None)
        else:
            take = self.takes(episode_id).get(take_id)
            if not take or take['line_id'] != line_id or take['status'] != 'ready' or take['dialogue_hash'] != line['dialogueHash']:
                raise ValueError('This take does not match the current dialogue revision.')
            end = take['duration_samples'] if end is None else end
            if not isinstance(start, int) or not isinstance(end, int) or not 0 <= start < end <= take['duration_samples']:
                raise ValueError('Trim ranges must be valid whole sample indices inside the recording.')
            selections[line_id] = {'takeId': take_id, 'startSample': start, 'endSample': end}
        return self.save(revision['source'], expected, selections)

    def add_take(self, take):
        columns = ['id','episode_id','line_id','dialogue_hash','filename','original_path','working_path',
                   'duration_samples','sha256','status','diagnostics','waveform','created']
        stored = dict(take)
        for name in ['original_path','working_path']:
            if stored[name]:
                stored[name] = str(Path(stored[name]).relative_to(self.directory))
        values = [json.dumps(stored[k]) if k in ['diagnostics','waveform'] else stored[k] for k in columns]
        with self.connect() as db:
            db.execute(f"INSERT INTO takes ({','.join(columns)}) VALUES ({','.join('?' for _ in columns)})", values)

    def queue(self, episode_id, expected):
        snapshot = self.get(episode_id)
        if snapshot['revision'] != expected:
            raise Conflict('The project changed. Reload before rendering.')
        job_id = 'job_' + uuid.uuid4().hex
        with self.connect() as db:
            db.execute('INSERT INTO jobs (id,episode_id,revision_id,status,progress,snapshot,created) VALUES (?,?,?,?,?,?,?)',
                       (job_id, episode_id, expected, 'queued', 0, json.dumps(snapshot['plan']), time.time()))
        return self.job(job_id)

    def job(self, job_id):
        with self.connect() as db:
            row = db.execute('SELECT * FROM jobs WHERE id=?', (job_id,)).fetchone()
        if not row:
            raise KeyError('Job not found.')
        job = dict(row)
        job['snapshot'] = json.loads(job['snapshot'])
        job['result'] = json.loads(job['result']) if job['result'] else None
        return job

    def jobs(self, episode_id):
        with self.connect() as db:
            ids = [r['id'] for r in db.execute('SELECT id FROM jobs WHERE episode_id=? ORDER BY created DESC LIMIT 20', (episode_id,))]
        return [self.job(i) for i in ids]

    def claim(self):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute("UPDATE jobs SET status='queued',error='Worker interrupted; retrying.' WHERE status='running' AND heartbeat < ? AND attempts < 3", (time.time()-300,))
            db.execute("UPDATE jobs SET status='failed',error='Worker interrupted repeatedly. Queue a fresh preview.' WHERE status='running' AND heartbeat < ? AND attempts >= 3", (time.time()-300,))
            row = db.execute("SELECT id FROM jobs WHERE status='queued' ORDER BY created LIMIT 1").fetchone()
            if not row:
                return None
            db.execute("UPDATE jobs SET status='running',attempts=attempts+1,heartbeat=?,error=NULL WHERE id=?", (time.time(),row['id']))
        return self.job(row['id'])

    def update_job(self, job_id, status=None, progress=None, result=None, error=None):
        with self.connect() as db:
            db.execute("UPDATE jobs SET status=COALESCE(?,status),progress=COALESCE(?,progress),result=COALESCE(?,result),error=?,heartbeat=? WHERE id=? AND (status != 'canceled' OR ? = 'canceled')",
                       (status,progress,json.dumps(result) if result else None,error,time.time(),job_id,status))
