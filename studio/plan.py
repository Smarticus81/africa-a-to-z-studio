"""Documented v0 script grammar and sample-accurate rough-cut planning."""
import copy
import hashlib
import math
import re

FPS, SAMPLE_RATE, SAMPLES_PER_FRAME = 24, 48000, 2000


def digest(value):
    return hashlib.sha256(value.encode('utf-8')).hexdigest()


class ScriptError(ValueError):
    def __init__(self, message, line=0):
        self.line = line
        super().__init__(f'Line {line}: {message}' if line else message)


def parse(source):
    if not source.strip() or len(source) > 100000:
        raise ScriptError('Enter a script between 1 and 100,000 characters.')
    if any(ord(c) < 32 and c not in '\t\n\r' for c in source):
        raise ScriptError('Remove control characters from the script before importing.')
    plan = {'fps': FPS, 'sampleRate': SAMPLE_RATE, 'sourceRevision': digest(source)[:12],
            'cast': [], 'shots': [], 'unassigned': []}
    ids, speakers, shot = set(), set(), None

    def identifier(value, number):
        if not re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]{0,63}', value) or value in ids:
            raise ScriptError(f'Invalid or duplicate ID: {value}', number)
        ids.add(value)
        return value

    def seconds(value, number, minimum=0):
        if not re.fullmatch(r'\d+', value) or not minimum <= int(value) <= 3600:
            raise ScriptError('Timing must be whole seconds within 0–3600 (shot durations must be positive).', number)
        return int(value)

    for number, raw in enumerate(source.splitlines(), 1):
        text = raw.strip()
        if not text or text.startswith('#'):
            continue
        parts = [p.strip() for p in text.split('|')]
        if text.startswith('@episode '):
            if len(parts) != 3 or 'episodeId' in plan:
                raise ScriptError('Use one @episode ID | title | target seconds.', number)
            plan.update(episodeId=identifier(parts[0][9:].strip(), number), title=parts[1], targetSeconds=seconds(parts[2], number, 1))
        elif text.startswith('@cast '):
            if len(parts) != 2 or not parts[1]:
                raise ScriptError('Use @cast ID | display name.', number)
            role = identifier(parts[0][6:].strip(), number)
            speakers.add(role)
            plan['cast'].append({'id': role, 'name': parts[1]})
        elif text.startswith('@shot '):
            if len(parts) != 6 or not parts[1] or not parts[2]:
                raise ScriptError('Use @shot ID | template | asset | seconds | hold seconds | direction.', number)
            shot = {'id': identifier(parts[0][6:].strip(), number), 'template': parts[1], 'assetKey': parts[2],
                    'plannedFrames': seconds(parts[3], number, 1) * FPS,
                    'holdFrames': seconds(parts[4], number) * FPS, 'direction': parts[5], 'lines': []}
            plan['shots'].append(shot)
        elif text.startswith('@'):
            raise ScriptError('Unknown directive. Use @episode, @cast, or @shot.', number)
        elif len(parts) == 4:
            if shot is None:
                raise ScriptError('Dialogue needs a preceding @shot.', number)
            if parts[1] not in speakers:
                raise ScriptError(f'Unknown speaker: {parts[1]}. Declare the role with @cast first.', number)
            if not parts[2] or not parts[3] or len(parts[3]) > 2000:
                raise ScriptError('Dialogue needs a language and 1–2,000 characters of text.', number)
            shot['lines'].append({'id': identifier(parts[0], number), 'speaker': parts[1], 'language': parts[2],
                                  'text': parts[3], 'sourceLine': number,
                                  'dialogueHash': digest('|'.join(parts[1:]))})
        else:
            plan['unassigned'].append({'sourceLine': number, 'text': raw})
    if 'episodeId' not in plan or not plan['cast'] or not plan['shots']:
        raise ScriptError('A script needs @episode, @cast and @shot declarations.')
    if len(plan['shots']) > 100 or any(not s['lines'] for s in plan['shots']):
        raise ScriptError('Use at most 100 shots, with at least one dialogue line in every shot.')
    return plan


def compile_plan(parsed, selections=None, takes=None):
    """All ranges are half-open; audio is never rounded or squeezed into a shot."""
    plan = copy.deepcopy(parsed)
    selections, takes = selections or {}, takes or {}
    frame = 0
    for shot in plan['shots']:
        cursor, previous = 12 * SAMPLES_PER_FRAME, None
        shot['start'] = frame
        for line in shot['lines']:
            if previous is not None and previous != line['speaker']:
                cursor += 6 * SAMPLES_PER_FRAME
            selection = selections.get(line['id'])
            take = takes.get(selection['takeId']) if selection else None
            valid = take and take['dialogue_hash'] == line['dialogueHash'] and take['status'] == 'ready'
            samples = (selection['endSample'] - selection['startSample']) if valid else max(57600, len(line['text'].split()) * 19200)
            line.update(startSample=cursor, endSample=cursor + samples, missingVoice=not bool(valid),
                        selection=selection if valid else None, take=take if valid else None)
            cursor += samples
            previous = line['speaker']
        duration = max(shot['plannedFrames'], math.ceil(cursor / SAMPLES_PER_FRAME) + shot['holdFrames'])
        shot.update(durationFrames=duration, end=frame + duration, extensionFrames=duration-shot['plannedFrames'])
        frame += duration
    plan['totalFrames'] = frame
    if frame > FPS * 3600:
        raise ScriptError('This rough-cut build supports episodes up to one hour.')
    plan['durationSeconds'] = frame / FPS
    plan['blockers'] = blockers(plan)
    return plan


def blockers(plan):
    items = []
    for shot in plan['shots']:
        items.append({'code':'ASSET_DRAFT','target':shot['id'],'message':f"{shot['assetKey']}: artwork is missing or unapproved."})
        for line in shot['lines']:
            if line['missingVoice']:
                items.append({'code':'MISSING_TAKE','target':line['id'],'message':f"{line['id']}: choose a recording for {line['speaker']}."})
            items.append({'code':'PERMISSION_PENDING','target':line['id'],'message':f"{line['id']}: recording and publication permissions need review."})
    items.extend([{'code':'LANGUAGE_PENDING','target':'review','message':'Language and cultural review has not been recorded.'},
                  {'code':'REVIEW_PENDING','target':'review','message':'A producer must approve the exact final render.'}])
    items += [{'code':'UNASSIGNED_TEXT','target':'script','message':f"Line {x['sourceLine']} is unassigned: {x['text']}"} for x in plan['unassigned']]
    return items
