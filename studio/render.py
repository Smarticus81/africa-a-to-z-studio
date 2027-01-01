import hashlib
from html import escape
import json
import math
from pathlib import Path
import shutil
import subprocess
import wave
import zipfile

from playwright.sync_api import sync_playwright

from .media import command, working_copy
from .stage import render_frame


class Canceled(Exception):
    pass


def clock(samples, srt=False):
    millis = round(samples / 48)
    hours, remainder = divmod(millis, 3600000)
    minutes, remainder = divmod(remainder, 60000)
    seconds, ms = divmod(remainder, 1000)
    return f'{hours:02}:{minutes:02}:{seconds:02}{"," if srt else "."}{ms:03}'


def captions(plan, srt=False):
    output = [] if srt else ['WEBVTT', '']
    for index,line in enumerate((l for s in plan['shots'] for l in s['lines']),1):
        shot = next(s for s in plan['shots'] if line in s['lines'])
        offset = shot['start'] * 2000
        text = ('[Missing recording] ' if line['missingVoice'] else '') + line['text']
        output.extend([str(index),f"{clock(offset+line['startSample'],srt)} --> {clock(offset+line['endSample'],srt)}",escape(text),''])
    return '\n'.join(output) + '\n'


def write_audio(plan, path):
    with wave.open(str(path), 'wb') as output:
        output.setparams((1,2,48000,0,'NONE','not compressed'))
        cursor = 0

        def silence(count):
            while count:
                chunk = min(count,48000)
                output.writeframesraw(b'\0\0' * chunk)
                count -= chunk

        for shot in plan['shots']:
            for line in shot['lines']:
                start = shot['start'] * 2000 + line['startSample']
                end = shot['start'] * 2000 + line['endSample']
                silence(start-cursor)
                if line['take']:
                    selection = line['selection']
                    with wave.open(str(working_copy(line['take'])),'rb') as source:
                        source.setpos(selection['startSample'])
                        remaining = selection['endSample'] - selection['startSample']
                        while remaining:
                            chunk = min(remaining,48000)
                            output.writeframesraw(source.readframes(chunk))
                            remaining -= chunk
                else:
                    silence(end-start)
                cursor = end
        silence(plan['totalFrames'] * 2000 - cursor)


def render_job(store, job):
    plan, job_id = job['snapshot'],job['id']
    directory = store.directory / 'renders' / job_id
    directory.mkdir(exist_ok=True)
    cache = store.directory / 'cache'
    segments = []
    boundaries = []
    for shot in plan['shots']:
        points = sorted({0,shot['durationFrames'],shot['durationFrames']-shot['holdFrames'],
                         *[math.ceil(l[k]/2000) for l in shot['lines'] for k in ['startSample','endSample']]})
        boundaries += [(shot,a,b) for a,b in zip(points,points[1:]) if b > a]
    chromium = shutil.which('chromium') or shutil.which('chromium-browser')
    if not chromium:
        raise ValueError('Chromium is required for local SVG rendering. Install it and retry.')
    chromium_version = command([chromium,'--version']).decode().strip()
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=chromium,headless=True,args=['--no-sandbox','--disable-dev-shm-usage'])
        page = browser.new_page(viewport={'width':960,'height':540},device_scale_factor=1)
        # The renderer is deliberately incapable of fetching external assets.
        page.route('**/*', lambda route: route.abort())
        for index,(shot,start,end) in enumerate(boundaries):
            if store.job(job_id)['status'] == 'canceled':
                browser.close()
                raise Canceled()
            svg = render_frame(plan,shot,start)
            key = hashlib.sha256((chromium_version + svg + str(end-start)).encode()).hexdigest()
            clip = cache / (key + '.mp4')
            if not clip.exists():
                png = directory / f'{index:03}.png'
                page.set_content('<html><body style="margin:0">' + svg + '</body></html>')
                page.evaluate('document.fonts.ready')
                page.screenshot(path=str(png))
                temp = cache / (key + '.partial.mp4')
                command(['ffmpeg','-nostdin','-v','error','-y','-loop','1','-framerate','24','-i',str(png),
                         '-frames:v',str(end-start),'-an','-c:v','libx264','-threads','2','-preset','ultrafast',
                         '-tune','stillimage','-crf','23','-pix_fmt','yuv420p',str(temp)])
                temp.replace(clip)
            segments.append(clip)
            store.update_job(job_id,progress=round((index+1)/len(boundaries)*0.8,3))
        browser.close()
    listing = directory / 'segments.txt'
    listing.write_text(''.join(f"file '{p.as_posix()}'\n" for p in segments))
    audio = directory / 'dialogue.wav'
    write_audio(plan,audio)
    store.update_job(job_id,progress=.85)
    if store.job(job_id)['status'] == 'canceled':
        raise Canceled()
    temporary = directory / 'preview.partial.mp4'
    command(['ffmpeg','-nostdin','-v','error','-y','-f','concat','-safe','0','-i',str(listing),'-i',str(audio),
             '-map','0:v:0','-map','1:a:0','-c:v','copy','-c:a','aac','-ar','48000','-b:a','128k',
             '-t',str(plan['totalFrames']/24),'-movflags','+faststart',str(temporary)])
    probe = json.loads(command(['ffprobe','-v','error','-show_streams','-show_format','-of','json',str(temporary)]))
    streams = {s['codec_type']:s for s in probe['streams']}
    if int(streams['video']['nb_frames']) != plan['totalFrames'] or streams['video']['avg_frame_rate'] != '24/1':
        raise ValueError('The encoded frame count or rate did not match the plan.')
    if abs(float(streams['audio']['duration']) - plan['durationSeconds']) > 1/24:
        raise ValueError('Encoded audio duration did not match the picture.')
    command(['ffmpeg','-nostdin','-v','error','-i',str(temporary),'-f','null','-'])
    if store.job(job_id)['status'] == 'canceled':
        raise Canceled()
    temporary.replace(directory / 'preview.mp4')
    (directory / 'captions.vtt').write_text(captions(plan),encoding='utf-8')
    (directory / 'captions.srt').write_text(captions(plan,True),encoding='utf-8')
    (directory / 'transcript.txt').write_text('DRAFT — not approved for release\n\n' + '\n'.join(f"{l['speaker']}: {l['text']}" for s in plan['shots'] for l in s['lines']),encoding='utf-8')
    report = {'revision':job['revision_id'],'frames':plan['totalFrames'],'fps':24,'sampleRate':48000,
              'durationSeconds':plan['durationSeconds'],'width':960,'height':540,'chromium':chromium_version,
              'ffmpeg':command(['ffmpeg','-version']).decode().splitlines()[0],
              'decoded':True,'draft':True,'blockers':plan['blockers']}
    (directory / 'report.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    # Explicit public-file allowlist: no takes, original media, secrets, or contacts.
    names = ['preview.mp4','captions.vtt','captions.srt','transcript.txt','report.json']
    with zipfile.ZipFile(directory / 'draft-package.zip','w',zipfile.ZIP_DEFLATED) as package:
        for name in names:
            package.write(directory / name,name)
    result = {'artifacts':names + ['draft-package.zip'],'report':report}
    store.update_job(job_id,status='succeeded',progress=1,result=result)
    return result
