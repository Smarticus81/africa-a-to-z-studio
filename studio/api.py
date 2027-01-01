import json
import os
from pathlib import Path
import uuid

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .media import ingest, working_copy
from .plan import ScriptError, parse
from .stage import render_frame
from .store import Conflict, ROOT, Store


class ImportRequest(BaseModel):
    source: str = Field(max_length=100000)
    expectedRevision: str | None = None


class RevisionRequest(BaseModel):
    expectedRevision: str


class SelectionRequest(RevisionRequest):
    takeId: str | None
    startSample: int = 0
    endSample: int | None = None


def public(data):
    """Do not expose private storage paths in the browser's project state."""
    if isinstance(data,list):
        return [public(x) for x in data]
    if isinstance(data,dict):
        return {k:public(v) for k,v in data.items() if k not in ['original_path','working_path','snapshot']}
    return data


def create_app(store=None):
    store = store or Store()
    app = FastAPI(title='Africa A to Z Studio',version='0.1.0')
    app.state.store = store
    from .production.api import register
    register(app,store)

    @app.exception_handler(KeyError)
    async def missing(request, exc):
        return Response(json.dumps({'detail':str(exc)}),status_code=404,media_type='application/json')

    @app.exception_handler(Conflict)
    async def conflict(request, exc):
        return Response(json.dumps({'detail':str(exc)}),status_code=409,media_type='application/json')

    @app.exception_handler(ValueError)
    async def invalid(request, exc):
        return Response(json.dumps({'detail':str(exc)}),status_code=422,media_type='application/json')

    if not store.list_episodes():
        store.save((ROOT / 'fixtures/ZA-DEMO-01.txt').read_text(encoding='utf-8'))

    @app.get('/api/health')
    def health():
        return {'status':'ready','service':'africa-a-to-z-studio','version':2}

    @app.get('/api/episodes')
    def episodes():
        return store.list_episodes()

    @app.post('/api/episodes/import')
    def import_script(body:ImportRequest):
        return public(store.save(body.source,body.expectedRevision))

    @app.get('/api/episodes/{episode_id}')
    def episode(episode_id:str,revision:str | None=None):
        return public(store.get(episode_id,revision))

    @app.post('/api/episodes/{episode_id}/plan')
    def plan(episode_id:str):
        return public(store.get(episode_id)['plan'])

    @app.get('/api/episodes/{episode_id}/stage.svg')
    def stage(episode_id:str,shot:str,frame:int=12,revision:str | None=None):
        plan = store.get(episode_id,revision)['plan']
        selected = next((s for s in plan['shots'] if s['id']==shot),None)
        if selected is None:
            raise KeyError('Shot not found.')
        svg = render_frame(plan,selected,max(0,min(frame,selected['durationFrames']-1)))
        return Response(svg,media_type='image/svg+xml',headers={'Cache-Control':'no-cache'})

    @app.post('/api/episodes/{episode_id}/lines/{line_id}/takes')
    def upload(episode_id:str,line_id:str,expectedRevision:str=Form(),file:UploadFile=File()):
        revision = store.get(episode_id)
        if revision['revision'] != expectedRevision:
            raise Conflict('The script changed. Reload before adding this recording.')
        line = next((l for s in revision['plan']['shots'] for l in s['lines'] if l['id']==line_id),None)
        if line is None:
            raise KeyError('Line not found.')
        take_id = 'take_' + uuid.uuid4().hex
        original = store.directory / 'originals' / take_id
        count = 0
        with original.open('xb') as output:
            while chunk := file.file.read(1024*1024):
                count += len(chunk)
                if count > 64 * 1024 * 1024:
                    output.close()
                    original.unlink()
                    raise HTTPException(413,'Maximum recording size is 64 MiB.')
                output.write(chunk)
            output.flush()
            os.fsync(output.fileno())
        take = ingest(store,episode_id,line,original,file.filename or 'recording',take_id)
        if take['status'] != 'ready':
            raise HTTPException(422,{'message':take['diagnostics'][0],'takeId':take_id,'originalPreserved':True})
        # Optimistic locking prevents an upload from silently changing a newer script.
        return public(store.select(episode_id,line_id,expectedRevision,take_id))

    @app.put('/api/episodes/{episode_id}/lines/{line_id}/selection')
    def selection(episode_id:str,line_id:str,body:SelectionRequest):
        return public(store.select(episode_id,line_id,body.expectedRevision,body.takeId,body.startSample,body.endSample))

    @app.get('/api/episodes/{episode_id}/takes/{take_id}/audio')
    def audio(episode_id:str,take_id:str,original:bool=False):
        take = store.takes(episode_id).get(take_id)
        if not take:
            raise KeyError('Recording not found.')
        path = take['original_path'] if original else str(working_copy(take)) if take['working_path'] else None
        if not path:
            raise KeyError('No decoded recording is available.')
        return FileResponse(path,filename=take['filename'] if original else take_id+'.wav',media_type=None if original else 'audio/wav')

    @app.post('/api/episodes/{episode_id}/preview')
    def preview(episode_id:str,body:RevisionRequest):
        return public(store.queue(episode_id,body.expectedRevision))

    @app.post('/api/episodes/{episode_id}/export')
    def release(episode_id:str,body:RevisionRequest):
        episode = store.get(episode_id)
        if episode['revision'] != body.expectedRevision:
            raise Conflict('The project changed. Reload before exporting.')
        raise HTTPException(409,{'message':'Final release is blocked. A watermarked draft is available through Build preview.',
                                 'blockers':episode['plan']['blockers']})

    @app.get('/api/episodes/{episode_id}/jobs')
    def jobs(episode_id:str):
        return public(store.jobs(episode_id))

    @app.get('/api/jobs/{job_id}')
    def job(job_id:str):
        return public(store.job(job_id))

    @app.delete('/api/jobs/{job_id}')
    def cancel(job_id:str):
        job = store.job(job_id)
        if job['status'] in ['queued','running']:
            store.update_job(job_id,status='canceled',error='Canceled by producer.')
        return public(store.job(job_id))

    @app.get('/api/jobs/{job_id}/files/{name}')
    def artifact(job_id:str,name:str):
        job = store.job(job_id)
        if job['status'] != 'succeeded' or name not in job['result']['artifacts']:
            raise KeyError('Completed output not found.')
        path = store.directory / 'renders' / job_id / name
        media = {'mp4':'video/mp4','vtt':'text/vtt','zip':'application/zip'}.get(path.suffix[1:])
        return FileResponse(path,media_type=media,filename=name if path.suffix != '.mp4' else None)

    if (ROOT / 'dist').exists():
        app.mount('/',StaticFiles(directory=ROOT / 'dist',html=True),name='studio')
    return app
