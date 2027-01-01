import array
import io
import json
from pathlib import Path
import random
import socket
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import wave
import zipfile
import xml.etree.ElementTree as ET

from fastapi.testclient import TestClient
from studio.api import create_app
from studio.media import command, ingest
from studio.plan import ScriptError, compile_plan, parse
from studio.render import captions, render_job, write_audio
from studio.store import Conflict, ROOT, Store
from studio.stage import render_frame

SOURCE = (ROOT/'fixtures/ZA-DEMO-01.txt').read_text(encoding='utf-8')


def test_signal(path, seconds=2):
    """Nonmusical decoder fixture, never a substitute for a performer's voice."""
    rng = random.Random(19)
    with wave.open(str(path),'wb') as output:
        output.setparams((1,2,48000,0,'NONE','not compressed'))
        output.writeframes(array.array('h',[rng.randint(-1800,1800) for _ in range(int(seconds*48000))]).tobytes())


class PlanTests(unittest.TestCase):
    def test_reconstructed_fixture_contract_and_determinism(self):
        plan = compile_plan(parse(SOURCE))
        self.assertEqual(plan,compile_plan(parse(SOURCE)))
        self.assertEqual(len(plan['cast']),2)
        self.assertEqual(sum(len(s['lines']) for s in plan['shots']),9)
        self.assertEqual(len(plan['shots']),8)
        self.assertEqual(plan['totalFrames'],2160)
        self.assertEqual(plan['shots'][5]['holdFrames'],120)
        self.assertEqual([s['end'] for s in plan['shots']],[240,528,816,1056,1320,1608,1896,2160])

    def test_invalid_id_speaker_and_timing_have_line_numbers(self):
        for source in [SOURCE.replace('L02 |','L01 |'), SOURCE.replace('L02 | amahle','L02 | missing'),
                       SOURCE.replace('12 | 1 | Amahle','1.5 | 1 | Amahle'), SOURCE.replace('12 | 1 | Amahle','-1 | 1 | Amahle')]:
            with self.subTest(source=source),self.assertRaisesRegex(ScriptError,'Line \\d+'):
                parse(source)

    def test_prose_is_preserved_as_unassigned(self):
        plan = compile_plan(parse(SOURCE+'\nA producer note without an assigned speaker\n'))
        self.assertEqual(plan['unassigned'][0]['text'],'A producer note without an assigned speaker')
        self.assertIn('UNASSIGNED_TEXT',[b['code'] for b in plan['blockers']])

    def test_svg_escapes_script_text_and_rejects_control_characters(self):
        plan = compile_plan(parse(SOURCE.replace('amahle-desk','x'*49+'&<asset>')))
        svg = render_frame(plan,plan['shots'][1],12)
        ET.fromstring(svg)
        with self.assertRaises(ScriptError):
            parse(SOURCE+'\x00')

    def test_longer_take_extends_timeline_and_preserves_quiz_hold(self):
        parsed = parse(SOURCE)
        line = parsed['shots'][5]['lines'][0]
        samples = 966001
        take = {'id':'test','dialogue_hash':line['dialogueHash'],'status':'ready'}
        plan = compile_plan(parsed,{'L07':{'takeId':'test','startSample':0,'endSample':samples}},{'test':take})
        quiz = plan['shots'][5]
        self.assertEqual(quiz['lines'][0]['endSample'],24000+samples)
        self.assertEqual(quiz['durationFrames'],616)
        self.assertEqual(quiz['holdFrames'],120)
        self.assertEqual(plan['shots'][6]['start'],1936)
        self.assertEqual(plan['totalFrames'],2488)
        self.assertIn('00:01:15.625',captions(plan))


class StoreAndMediaTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = Store(self.temp.name)
        self.episode = self.store.save(SOURCE)
        self.client = TestClient(create_app(self.store))

    def tearDown(self):
        self.client.close()
        self.temp.cleanup()

    def upload(self, path, line='L02', revision=None):
        with path.open('rb') as recording:
            return self.client.post(f'/api/episodes/ZA-DEMO-01/lines/{line}/takes',
                                    data={'expectedRevision':revision or self.episode['revision']},
                                    files={'file':(path.name,recording,'application/octet-stream')})

    def test_revision_conflicts_and_direction_only_retains_take(self):
        path = Path(self.temp.name)/'recording.wav'; test_signal(path)
        response = self.upload(path)
        self.assertEqual(response.status_code,200,response.text)
        updated = response.json()
        self.assertNotIn('original_path',response.text)
        selection = updated['plan']['shots'][1]['lines'][0]['selection']
        directed = self.store.save(SOURCE.replace('opens her yellow','opens her bright yellow'),updated['revision'])
        self.assertEqual(directed['plan']['shots'][1]['lines'][0]['selection'],selection)
        rewritten = self.store.save(directed['source'].replace('Molo! Hello!','Molo! Welcome!'),directed['revision'])
        self.assertTrue(rewritten['plan']['shots'][1]['lines'][0]['missingVoice'])
        self.assertEqual(len(rewritten['takes']),1)
        self.assertFalse(self.store.get('ZA-DEMO-01',updated['revision'])['plan']['shots'][1]['lines'][0]['missingVoice'])
        with self.assertRaises(Conflict):
            self.store.save(SOURCE,updated['revision'])
        self.assertEqual(self.upload(path).status_code,409)

    def test_invalid_recording_preserves_original_and_does_not_change_revision(self):
        path = Path(self.temp.name)/'broken.mp3'; path.write_bytes(b'not an audio file')
        response = self.upload(path)
        self.assertEqual(response.status_code,422)
        self.assertTrue(response.json()['detail']['originalPreserved'])
        take = next(iter(self.store.takes('ZA-DEMO-01').values()))
        self.assertEqual(Path(take['original_path']).read_bytes(),path.read_bytes())
        self.assertEqual(take['status'],'rejected')
        self.assertEqual(self.store.get('ZA-DEMO-01')['revision'],self.episode['revision'])

    def test_playlist_with_remote_media_is_rejected(self):
        path=Path(self.temp.name)/'not-local.m3u8'
        path.write_text('#EXTM3U\n#EXT-X-TARGETDURATION:3\n#EXTINF:3,\nhttp://127.0.0.1:9/not-a-local-recording.ts\n#EXT-X-ENDLIST\n')
        response=self.upload(path)
        self.assertEqual(response.status_code,422)
        self.assertTrue(response.json()['detail']['originalPreserved'])

    def test_wav_m4a_webm_mp3_ogg_decode_to_48khz_and_keep_original(self):
        original = Path(self.temp.name)/'fixture.wav'; test_signal(original,.5)
        line = parse(SOURCE)['shots'][1]['lines'][0]
        for ext,codec in [('wav','pcm_s16le'),('m4a','aac'),('webm','libopus'),('mp3','libmp3lame'),('ogg','libopus')]:
            with self.subTest(format=ext):
                encoded = Path(self.temp.name)/('input.'+ext)
                command(['ffmpeg','-nostdin','-v','error','-y','-i',str(original),'-c:a',codec,str(encoded)])
                take = ingest(self.store,'ZA-DEMO-01',line,encoded,encoded.name,'format_'+ext)
                self.assertEqual(take['status'],'ready',take['diagnostics'])
                with wave.open(take['working_path']) as wav:
                    self.assertEqual(wav.getframerate(),48000)
                    self.assertEqual(wav.getnchannels(),1)
                    self.assertAlmostEqual(wav.getnframes()/48000,.5,delta=.06)
                self.assertEqual(Path(take['original_path']).read_bytes(),encoded.read_bytes())

    def test_trim_and_release_gate(self):
        path=Path(self.temp.name)/'take.wav'; test_signal(path)
        updated=self.upload(path).json()
        take_id=updated['plan']['shots'][1]['lines'][0]['selection']['takeId']
        response=self.client.put('/api/episodes/ZA-DEMO-01/lines/L02/selection',json={'expectedRevision':updated['revision'],'takeId':take_id,'startSample':12000,'endSample':84000})
        self.assertEqual(response.status_code,200,response.text)
        line=response.json()['plan']['shots'][1]['lines'][0]
        self.assertEqual(line['endSample']-line['startSample'],72000)
        blocked=self.client.post('/api/episodes/ZA-DEMO-01/export',json={'expectedRevision':response.json()['revision']})
        self.assertEqual(blocked.status_code,409)
        self.assertIn('ASSET_DRAFT',[b['code'] for b in blocked.json()['detail']['blockers']])

    def test_jobs_capture_immutable_revision_and_cancellation(self):
        job=self.store.queue('ZA-DEMO-01',self.episode['revision'])
        self.store.save(SOURCE.replace('Two ways','Two lovely ways'),self.episode['revision'])
        self.assertEqual(self.store.claim()['id'],job['id'])
        self.assertEqual(self.store.job(job['id'])['snapshot']['title'],'Two ways to say hello')
        self.client.delete('/api/jobs/'+job['id'])
        self.store.update_job(job['id'],status='succeeded',result={'artifacts':['preview.mp4']})
        self.assertEqual(self.store.job(job['id'])['status'],'canceled')
        self.assertEqual(self.client.get('/api/jobs/'+job['id']+'/files/preview.mp4').status_code,404)

    def test_offline_api_has_no_external_connection_requirement(self):
        with patch.object(socket,'create_connection',side_effect=AssertionError('Network connection attempted')):
            self.assertEqual(self.client.get('/api/episodes/ZA-DEMO-01').status_code,200)
            self.assertEqual(self.client.get('/api/episodes/ZA-DEMO-01/stage.svg?shot=S02&frame=12').status_code,200)
            self.assertEqual(self.client.post('/api/episodes/ZA-DEMO-01/preview',json={'expectedRevision':self.episode['revision']}).status_code,200)


class RenderTests(unittest.TestCase):
    def test_full_90_second_offline_rough_cut_with_one_imported_test_recording(self):
        with tempfile.TemporaryDirectory() as temp:
            store=Store(temp)
            episode=store.save(SOURCE)
            signal=Path(temp)/'originals/technical-test-signal.wav'; test_signal(signal,2)
            line=parse(SOURCE)['shots'][1]['lines'][0]
            take=ingest(store,episode['id'],line,signal,signal.name,'take_test')
            episode=store.select(episode['id'],'L02',episode['revision'],take['id'])
            job=store.queue(episode['id'],episode['revision']); job=store.claim()
            with patch.object(socket,'create_connection',side_effect=AssertionError('External network attempted')):
                result=render_job(store,job)
            self.assertTrue(result['report']['decoded'])
            self.assertEqual(result['report']['frames'],2160)
            self.assertEqual(store.job(job['id'])['status'],'succeeded')
            output=store.directory/'renders'/job['id']
            info=json.loads(command(['ffprobe','-v','error','-show_streams','-of','json',str(output/'preview.mp4')]))
            self.assertEqual(info['streams'][0]['avg_frame_rate'],'24/1')
            self.assertEqual(int(info['streams'][0]['nb_frames']),2160)
            self.assertAlmostEqual(float(info['streams'][1]['duration']),90,delta=1/24)
            self.assertIn('[Missing recording]',(output/'captions.vtt').read_text())
            with zipfile.ZipFile(output/'draft-package.zip') as package:
                self.assertEqual(set(package.namelist()),{'preview.mp4','captions.vtt','captions.srt','transcript.txt','report.json'})
            # Restore an independent copy with only database and referenced media;
            # discard derived caches, then verify exact selections/timing survive.
            import shutil
            restore=Path(temp)/'restored'; restore.mkdir()
            with store.connect() as db, __import__('sqlite3').connect(restore/'project.sqlite') as dest:
                db.backup(dest)
            shutil.copytree(store.directory/'originals',restore/'originals')
            restored=Store(restore).get(episode['id'])
            self.assertEqual(restored['plan']['totalFrames'],2160)
            self.assertEqual(restored['revision'],episode['revision'])
            restored_take=restored['plan']['shots'][1]['lines'][0]['take']
            self.assertTrue(str(restored_take['original_path']).startswith(str(restore)))
            write_audio(restored['plan'],restore/'restored-dialogue.wav')
            self.assertTrue(Path(restored_take['working_path']).exists())
            with wave.open(str(restore/'restored-dialogue.wav')) as wav:
                self.assertEqual(wav.getnframes(),90*48000)


if __name__=='__main__':
    unittest.main()
