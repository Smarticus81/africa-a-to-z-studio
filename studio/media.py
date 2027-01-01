import array
import hashlib
import json
from pathlib import Path
import subprocess
import time
import uuid
import wave

LOCAL_INPUT = ['-protocol_whitelist','file,pipe','-format_whitelist','wav,mov,matroska,mp3,ogg,flac,aac,aiff']


def command(args, timeout=120):
    return subprocess.run(args, check=True, capture_output=True, timeout=timeout).stdout


def working_copy(take):
    """Rebuild disposable decoded audio after cache deletion or project restore."""
    path = Path(take['working_path'])
    if not path.exists():
        temporary = path.with_name(path.stem + '-' + uuid.uuid4().hex + '.wav')
        try:
            command(['ffmpeg','-nostdin','-v','error','-y',*LOCAL_INPUT,'-i',take['original_path'],
                     '-map','0:a:0','-vn','-ac','1','-ar','48000','-c:a','pcm_s16le',str(temporary)])
            with wave.open(str(temporary),'rb') as decoded:
                if decoded.getnframes() != take['duration_samples']:
                    raise ValueError('Rebuilt audio changed length. Reimport and select the recording again.')
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
    return path


def ingest(store, episode_id, line, original, filename, take_id):
    """Original is already durably stored. A bad decoder never destroys it."""
    take = {'id':take_id,'episode_id':episode_id,'line_id':line['id'],'dialogue_hash':line['dialogueHash'],
            'filename':Path(filename).name[:200], 'original_path':str(original), 'working_path':None,
            'duration_samples':0,'sha256':hashlib.sha256(original.read_bytes()).hexdigest(),
            'status':'rejected','diagnostics':[],'waveform':[],'created':time.time()}
    working = store.directory / 'cache' / (take_id + '.wav')
    try:
        info = json.loads(command(['ffprobe','-v','error',*LOCAL_INPUT,'-show_streams','-show_format','-of','json',str(original)], 30))
        streams = [s for s in info['streams'] if s['codec_type'] == 'audio']
        duration = float(streams[0].get('duration') or info.get('format',{}).get('duration',0)) if streams else 0
        if not streams or not 0 < duration <= 600:
            raise ValueError('Choose an audio recording between 0 and 600 seconds.')
        command(['ffmpeg','-nostdin','-v','error','-y',*LOCAL_INPUT,'-i',str(original),'-map','0:a:0','-vn','-ac','1','-ar','48000','-c:a','pcm_s16le',str(working)])
        with wave.open(str(working),'rb') as wav:
            count = wav.getnframes()
            samples = array.array('h', wav.readframes(count))
        if count == 0 or count > 48000 * 600:
            raise ValueError('Decoded recording is empty or exceeds ten minutes.')
        peak = max(abs(s) for s in samples)
        if peak < 100:
            take['diagnostics'].append('Very quiet or silent recording: listen before using this take.')
        if sum(abs(s) >= 32760 for s in samples) / count > 0.001:
            take['diagnostics'].append('Possible clipping: compare with the original and consider a retake.')
        stride = max(1, count // 100)
        take.update(status='ready',working_path=str(working),duration_samples=count,
                    waveform=[round(max(abs(s) for s in samples[i:i+stride])/32768,3) for i in range(0,count,stride)][:100])
    except (subprocess.SubprocessError, ValueError, KeyError, IndexError, wave.Error, OverflowError) as exc:
        working.unlink(missing_ok=True)
        take['diagnostics'].append('Invalid or unsupported audio. The original was preserved; choose WAV, M4A, MP3, WebM or Ogg.')
    store.add_take(take)
    return take
