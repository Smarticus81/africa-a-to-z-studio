# Africa A to Z Studio

A working **milestone 1** local production pipeline, built from the emailed v0.1 specification. Paste a script, inspect the storyboard, import real recordings by line, select and trim takes, and render a watermarked MP4 with synchronized captions. Everything runs on the machine hosting the studio; there are no hosted generation, transcription, storage, analytics, or publishing services.

The email contained the specification only. Its companion `plan.py`, README, and fixture were not supplied. The parser implements the documented text grammar. `fixtures/ZA-DEMO-01.txt` is an explicitly **reconstructed draft**, with the documented two roles, nine lines, eight shots, 2,160 frames and five-second S06 pause. It is not a recovered copy of the original starter. Greetings and story details still require language and cultural review.

## Run locally

Prerequisites: Python 3.12+, Node 22.12+ (tested with 24.22.3), FFmpeg/ffprobe (tested with 7.1.5), and Chromium (tested with 156.0.8078.79). Put the three system executables on PATH. Dependencies need a connection during setup; the installed studio runs offline.

First-time setup on macOS/Linux:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
npm ci
npm run build
```

Start the API and local worker after setup.

```sh
.venv/bin/python run.py
```

On Windows, use `.venv\Scripts\python.exe` in place of `.venv/bin/python`. A Chromium executable must be discoverable as `chromium` or `chromium-browser` on PATH. The desktop installer and automatic system-dependency installation are later work.

This legacy editor is only available in local development. In another terminal, run `npm run dev -- --host 127.0.0.1 --port 5173 --strictPort` and open `http://127.0.0.1:5173/roughcut.html`. The normal studio on port 3000 opens producer chat. The launcher starts the API and a **separate** durable render worker, and stops the worker when the server exits. Default binding is loopback. For an authenticated Cloud preview, run `python3 run.py --host 0.0.0.0 --port 3000`; that build is still processing on the Cloud machine, not on your personal computer. Do not expose this producer API as a public contributor service: multi-user authentication and the private relay are outside milestone 1.

The existing prepared workspace can use `python3 run.py` directly. To work on the UI, run the production API on port 3000 and `npm run dev -- --host 127.0.0.1 --port 5173 --strictPort` in another terminal; Vite proxies `/api` locally. Rebuild the frontend after edits for the regular launcher.

## Reproducible demo

1. Open the seeded **Two ways to say hello** project. Its eight storyboard cards are 90 seconds at 24 fps. S06 protects five seconds for the question.
2. Use **Script desk** to paste/import UTF-8 `.txt` or `.md`, review the before/after changes, then apply a new revision. A new episode ID creates a separate project. Unknown prose is preserved as unassigned text; malformed directives, duplicate IDs, unknown speakers, and invalid times are rejected with line numbers.
3. Use **Casting & takes** or a shot's **Voice & timing** inspector. Import an actual performer recording for L02. WAV, M4A, MP3, WebM/Opus and Ogg/Opus are probed, decoded to mono 48 kHz PCM and measured. Files may be at most 64 MiB and ten minutes each. Select any matching take, listen to the original or decoded copy, and optionally trim with whole sample indices. This is a decoded copy, not an automatic enhancement.
4. Replace L07 with a recording longer than seven seconds. The question shot extends as necessary; the full recording and five-second hold survive, and subsequent shots move. A direction edit retains selections. A dialogue/role/language edit reopens only the changed line. Revisions remain inspectable through the revision menu.
5. Click **Build preview**, then **Review & export**. The separate worker generates real 960 × 540 H.264/AAC video, VTT, SRT, transcript, and a technical report. Original recordings are used only in their assigned slots. Missing recordings remain silent and are labeled in cards/captions. These are storyboard cuts, not finished character animation.
6. Download the MP4 or the draft ZIP. The worker checks frame count and stream durations and fully decodes the video before making outputs downloadable. The ZIP has an explicit file allowlist. Original takes and private working files stay out of it.
7. **Check final release** returns blockers. Missing artwork, permissions, language/cultural review and exact-render approval keep release closed. There is no approval bypass or automatic publication in this milestone.

No voice performance is supplied or synthesized. Automated tests use a clearly named, nonmusical technical signal in temporary projects; it is never seeded as a character voice.

## Script format

```text
@episode MY-EPISODE | A working title | 90
@cast narrator | Narrator
@shot S01 | presenter | approved-asset-key | 10 | 2 | Describe the intended picture.
L01 | narrator | en-ZA | The dialogue goes here.
```

The pipe is reserved. IDs are unique ASCII identifiers; dialogue supports Unicode. Times are whole seconds. Every shot needs dialogue. The first rough-cut build limits source to 100,000 characters, individual dialogue to 2,000 characters, shots to 100, and total runtime to one hour. It does not infer roles from free prose. Timing uses exclusive sample/frame ends, a 12-frame lead-in, a six-frame gap on a speaker change, and a protected hold. Estimated dialogue uses 150 words per minute with a 1.2-second minimum; selected recordings replace the estimate without time stretching.

For a standalone JSON plan without starting the app: `python3 plan.py fixtures/ZA-DEMO-01.txt`.

## Storage and worker

`STUDIO_DATA` selects the project directory (default `data/`):

```text
project.sqlite     SQLite schema v1; immutable source revisions and take selections
originals/         Original recording bytes, including rejected decoder inputs
assets/            Reserved for the next milestone
cache/             Disposable 48 kHz working audio and reusable picture segments
renders/           Isolated render jobs and downloadable draft packages
exports/           Reserved for approved final packages
snapshots/         Reserved for snapshot management
```

Media references in the database are relative to this directory. Back up a consistent SQLite backup plus `originals/` together. Working audio is regenerated from originals if cache was discarded. An automated integration test restores the database and originals into a fresh directory and rebuilds the dialogue track. A complete backup/restore UI is later work.

Render jobs capture immutable revisions. Work continues on that snapshot while the editor changes. A canceled or failed job cannot be downloaded as a final result. Canceled jobs retain reusable segments; queue a new preview to use them. Abandoned worker leases are recovered after five minutes with at most three attempts. Temporary render files are promoted only after validation. Segment keys include the SVG content, frame duration and installed Chromium version. The SVG stage is shared by the preview and renderer; Chromium is blocked from fetching network assets during rendering. The current milestone renders readable static cards at cue boundaries, not animated character rigs.

## Verify

```sh
.venv/bin/python -m unittest discover -s tests -v
npm run build
.venv/bin/python scripts/check_ui.py
```

The integration suite checks parsing/determinism, malformed input, original preservation on failure, WAV/M4A/WebM/MP3/Ogg decoding, stale revisions, take invalidation/retention, exact sample trims, longer-take timing, protected pauses, immutable jobs, cancellation, a complete 90-second offline rough cut, full output decode, ZIP contents, and restoration of originals. The browser check starts an isolated studio on port 3101 and checks desktop/mobile overflow, script diff/import, shot playback, audio import/trim, a real four-second draft, release blocking, and no external browser requests or JavaScript errors. It writes screenshots to ignored `test-results/`.

## Next milestones

1. Acting test: commissioned/cleared layered character rig, background and editable mouth/gesture poses, reviewed by a native speaker and art reviewer.
2. Complete the pilot with approved map, art, performances, language/cultural evidence, permissions and version-specific approval records.
3. Separate HTTPS contributor relay with scoped invitations, durable phone recording/upload, revocation, and producer-initiated sync. The local producer API is not this relay.
4. Series library, language editions, optional offline adapters, desktop packaging and complete backup/restore tools.

These depend on real assets, performances and human decisions. They are not represented as finished here.

## Dependencies and terms

Python packages are pinned in `requirements.txt`; frontend packages and transitive versions are pinned in `package-lock.json`. No runtime CDN is used. DejaVu Sans is bundled with its license in `public/fonts/LICENSE.txt`. FFmpeg/Chromium are installed system tools and their versions are recorded in each render report. Reproduce with those same versions when comparing rendered frames. Review codec, library, font, artwork and recording terms before distributing an installed application or episode.
