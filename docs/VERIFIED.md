# Milestone 1 verification

This build implements the specification's first Codex task. It stops at the local rough-cut milestone.

## Completed checks

- `npm run build`: TypeScript validation and Vite production build passed.
- `python3 -m unittest discover -s tests -v`: **13 tests passed**, including a full 90-second Chromium/FFmpeg render and full video decode.
- Parser: two roles, nine lines, eight shots, 2,160 frames; S06 hold is 120 frames. The fixture is reconstructed, because the original starter was not attached.
- Sample timing: a 966,001-sample replacement for L07 extends S06 to 616 frames, moves S07 to frame 1,936, and preserves the 120-frame pause. The episode becomes 2,488 frames.
- Audio: WAV, M4A, WebM/Opus, MP3 and Ogg/Opus decode to mono 48 kHz. Invalid inputs retain their original bytes. Playlists referencing remote media are rejected.
- Revisions: stale edits/uploads conflict; direction edits retain matching takes; dialogue edits invalidate that line's selection; older revisions remain intact.
- Trim ranges, immutable job snapshots, cancellation, final-release blocking, SVG escaping, and preservation of unassigned text passed.
- Offline checks: API operations run with external Python connections disabled; the renderer blocks browser network fetches; media decoding admits only local-file protocols and allowed media demuxers. The browser interface made no external requests.
- Restore: a consistent SQLite backup and original media were opened from a fresh directory; discarded working audio was regenerated and the complete dialogue track rebuilt.
- Browser automation: desktop at 1440 px and phone at 390 px had no horizontal page overflow. Script diff/import, shot navigation and playback, audio import/trim, four-second render, browser video playback, and release blocking passed without JavaScript errors. Screenshots are in ignored `test-results/`.
- Service: port 3000 returned the expected health response through loopback and the machine's non-loopback address. The private preview launcher is configured to restart it on environment wake.

## Demo output

The seeded South African pilot has a completed 90-second watermarked draft under **Review & export**. Its original MP4 is 960 × 540, 24 fps, H.264/AAC, 48 kHz, 2,160 frames, and was fully decoded before promotion. With no performer recordings provided, the demo is silent and missing voices are visibly labeled. VTT, SRT, a transcript and a technical report accompany it. Test signals were confined to temporary test projects.

## Deliberate milestone boundaries

No approved character rig, real map, artwork, recorded performance, language/cultural sign-off, permission agreement or final producer approval was supplied. These are correctly presented as missing. The first build renders storyboard cards, rather than character animation. It cannot approve a final release. Remote invitations, persistent phone recording/uploads, AI adapters, desktop packaging and multi-user review capture remain future work.

This instance runs on the Cloud machine. The same application defaults to a loopback-only server when launched on the producer's own computer; cloud preview access does not install it there.
