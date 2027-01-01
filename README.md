# Africa A to Z Studio

Open the studio, paste a script, choose a narrator, and select **Generate both videos**. The director adapts the script into a 6–8 minute landscape episode and a separate 15–30 second vertical cut. You can ask for revisions in chat or edit the script directly. The vertical cut appears first. Both videos are downloadable MP4s with captions. The app does not publish to social accounts.

## Production

The default narrator and warm storyteller are stock ElevenLabs voices. To add a custom narrator choose **Add a voice clone** and upload a clean sample from a consenting speaker. Enrollment transmits the sample to ElevenLabs. The original sample is not stored on the Railway volume. The voice is kept in the ElevenLabs account. If the service requires speaker verification, complete it there and return to the voice dialog. To use a professionally verified voice already in the account, set its ID as the default.

Chat and script adaptation use the OpenAI API. The worker synthesizes each scene with ElevenLabs character timestamps, measures the delivered speech, and revises length or adjusts pace within a bounded range. It uses a common FLUX.2 Pro character reference, Nano Banana Pro scene imagery, Kling Avatar v2 Pro audio-driven performances and Kling v3 Pro cutaways. Original dialogue drives the final mux. No generated music or incidental model audio is mixed into the episode. FFmpeg assembles 1920×1080 and 1080×1920 H.264/AAC masters at 24 fps. It embeds subtitles, burns captions into the vertical cut, checks dimensions and runtime, and decodes each completed export. Cultural and factual content still needs producer review before publication.

Plans, remote job receipts, completed scenes, and films persist on the Railway volume. Resuming a paused production reuses completed stages and known fal requests. If a submission is interrupted before a receipt is returned, the job pauses for investigation instead of silently resubmitting that scene. A repeated request to generate while a film is active reuses the active production. Starting a fresh production after completion incurs new provider charges. Each on-camera second and each cutaway can incur separate charges. Stop or limit spend in the provider dashboards. Final outputs are copied to the configured private Railway bucket.

## Railway setup

Deploy the repository as a Dockerfile service with **one replica** and a persistent volume mounted at `/data`. Railway exposes the service on `PORT` and checks `/api/health`. Set these four service variables, then apply changes:

| Variable | What to enter |
| --- | --- |
| STUDIO_PASSWORD | A long, unique password for the shared producer workspace |
| OPENAI_API_KEY | An OpenAI project key with access to the configured editorial model |
| ELEVENLABS_API_KEY | An ElevenLabs key with speech synthesis and voice creation permissions |
| FAL_KEY | A fal.ai key with credits for images and queued video generation |

The production API stays locked until a password is set. This deployment is one shared producer workspace. People given its password can access its films and use its configured provider accounts.

Optional settings: `STUDIO_EDITOR_MODEL` defaults to `gpt-6.3-astra`. `STUDIO_SPEECH_MODEL` defaults to `eleven_v4`. `STUDIO_DEFAULT_VOICE_ID` and `STUDIO_WARM_VOICE_ID` override stock voices. `STUDIO_IMAGE_MODEL`, `STUDIO_SCENE_MODEL`, `STUDIO_SYNC_MODEL` and `STUDIO_MOTION_MODEL` accept schema-compatible fal endpoint IDs. The service stores files under `STUDIO_DATA` (default in Docker: `/data/studio`). Private bucket archival uses `STUDIO_S3_ENDPOINT`, `STUDIO_S3_BUCKET`, `STUDIO_S3_REGION`, `STUDIO_S3_ACCESS_KEY_ID` and `STUDIO_S3_SECRET_ACCESS_KEY` as Railway bucket variable references.

## Develop

With Python 3.12, Node 22.12+, FFmpeg, ffprobe and Chromium installed:

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
npm ci
npm run build
.venv/bin/python run.py
```

Open http://127.0.0.1:3000. The local storyboard editor remains under **Storyboard editor**. Chat accepts a script without provider keys and explains which services need connecting. Run the backend suite with `python -m unittest discover -s tests -v` and the earlier storyboard UI check with `python scripts/check_ui.py`. Provider tests use fixtures, not paid calls. A live test requires funded credentials and a consented sample to test cloning.

The original local workflow is documented in [the rough-cut guide](docs/ROUGH-CUT.md).
