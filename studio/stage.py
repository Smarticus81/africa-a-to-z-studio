"""Pure, shared SVG storyboard stage. Only supplied text, never invented artwork."""
import base64
from functools import lru_cache
from html import escape
import textwrap

from .store import ROOT


@lru_cache(maxsize=1)
def font_data():
    return base64.b64encode((ROOT / 'public/fonts/StudioSans.ttf').read_bytes()).decode()


def wrapped(text, x, y, width, size, color, max_lines=5):
    lines = textwrap.wrap(text, width=width, break_long_words=True) or ['']
    lines = lines[:max_lines]
    return ''.join(f'<text x="{x}" y="{y+i*(size*1.4)}" font-size="{size}" fill="{color}">{escape(t)}</text>' for i,t in enumerate(lines))


def render_frame(plan, shot, local_frame):
    sample = local_frame * 2000
    active = next((l for l in shot['lines'] if l['startSample'] <= sample < l['endSample']), None)
    names = {c['id']:c['name'] for c in plan['cast']}
    in_hold = local_frame >= shot['durationFrames'] - shot['holdFrames']
    label = 'THINKING PAUSE' if in_hold and shot['template'] == 'quiz' else 'STORYBOARD / ARTWORK NEEDED'
    direction = wrapped(shot['direction'],64,160,53,25,'#f4f2df',4)
    cue = ''
    if active:
        status = 'MISSING VOICE' if active['missingVoice'] else 'SELECTED RECORDING'
        cue = f'<text x="64" y="366" font-size="12" fill="#99bc9c">{escape(names[active["speaker"]].upper())} / {status}</text>'
        cue += wrapped(active['text'],64,404,79,19,'#ffffff',3)
    else:
        cue = f'<text x="64" y="405" font-size="17" fill="#b8c5b7">{"Protected pause — no dialogue" if in_hold else "Silent storyboard interval"}</text>'
    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="960" height="540" viewBox="0 0 960 540">
    <style>@font-face{{font-family:Studio;src:url(data:font/ttf;base64,{font_data()})}}text{{font-family:Studio,sans-serif}}</style>
    <rect width="960" height="540" fill="#203a30"/>
    <path d="M650 0H960V335L800 400 650 250Z" fill="#284639"/>
    <circle cx="862" cy="122" r="90" fill="none" stroke="#385746" stroke-width="1"/>
    <circle cx="862" cy="122" r="60" fill="none" stroke="#385746" stroke-width="1"/>
    <text x="48" y="44" font-size="13" letter-spacing="3" fill="#d7e2b9">AFRICA A TO Z</text>
    <rect x="736" y="23" width="178" height="30" rx="15" fill="#d8e9aa"/>
    <text x="754" y="43" font-size="11" fill="#243a2f">DRAFT · NOT FOR RELEASE</text>
    <text x="64" y="104" font-size="11" letter-spacing="2" fill="#abc0a5">{escape(shot['id'])} / {escape(label)}</text>
    {direction}
    <path d="M64 318H896" stroke="#4c6654"/>{cue}
    <text x="48" y="513" font-size="11" fill="#adc0ae">{escape(plan['episodeId'])} · {escape(shot['template'])} · {escape(shot['assetKey'][:50])}</text>
    <text x="775" y="513" font-size="11" fill="#adc0ae">SHOT TIME · {local_frame/24:05.2f}s</text>
    </svg>'''
