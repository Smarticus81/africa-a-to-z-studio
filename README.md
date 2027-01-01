# Africa A to Z Studio

1. Paste a script in chat, choose an African narrator, and select **Generate preview**. The studio makes a 15–30 second vertical animation for Shorts or Reels and stops.
2. Watch the preview with sound. Check the accent, movement and lip sync. For another take, revise the script in chat or change the narrator and select **Generate new preview**.
3. Choose **Approve preview & make episode** to start the 6–8 minute landscape episode. Only this button approves a preview. Both cuts are downloadable MP4s with captions. The studio does not publish to social accounts.

Approval is saved against the exact preview, script and voice. It survives restarts. A changed script or narrator needs a fresh preview. Starting a new preview retires the previous pending version. Incomplete jobs from the earlier automatic workflow are archived with their existing files.

## Production

The built-in narrators are Sekou, Thandi and Danny from [ElevenLabs’ African accent collection](https://elevenlabs.io/text-to-speech/african-accent). These community voices require a paid plan with Voice Library API access. If a voice is unavailable, add the selected narrator to My Voices or choose another supported voice. The studio never substitutes a generic voice.

If ElevenLabs explicitly declines a built-in voice on plan grounds, the studio requests the same Eleven v4 voice ID via fal. Speech and any necessary caption alignment then use fal credits. This route is saved for that production, including the episode after approval. It does not apply to clones, authentication errors, spending limits or ambiguous failures.

For **Add a voice clone**, upload clean speech, confirm the speaker’s permission and confirm their distinct African accent. ElevenLabs receives the sample and keeps the clone in your account. The Railway volume does not retain the original recording. Complete any verification ElevenLabs requires. Confirm the accent of earlier clones in the same dialog before using them again. The producer judges accent by ear.

Chat and script adaptation use the OpenAI API. The worker synthesizes each scene with ElevenLabs character timestamps, measures the delivered speech, and revises length or adjusts pace within a bounded range. It uses a common FLUX.2 Pro character reference, Nano Banana Pro scene imagery, Kling Avatar v2 Pro audio-driven performances and Kling v3 Pro cutaways. The same paced recording drives each presenter’s lip sync and the final audio. The full episode reuses the preview’s narrator, character reference and creative direction. Topaz Aion interpolates each shot to 60 fps at its original speed before editing. No generated music or incidental model audio is mixed into the episode. FFmpeg assembles 1920×1080 and 1080×1920 H.264/AAC masters at 60 fps. It embeds subtitles, burns captions into the vertical cut, checks dimensions, frame rate, runtime and audio alignment, and decodes each completed export. Cultural and factual content still needs producer review before publication.

Plans, remote job receipts, completed scenes, and films persist on the Railway volume. Resuming a paused production reuses completed stages and known fal requests. If a submission is interrupted before a receipt is returned, the job pauses for investigation instead of silently resubmitting that scene. A repeated request to generate while a film is active reuses the active production. Starting a fresh production after completion incurs new provider charges. Each on-camera second and each cutaway can incur separate charges. Topaz interpolation adds a billed fal request per clip. The preview and the full episode are billed separately when started. Stop or limit spend in the provider dashboards. Final outputs are copied to the configured private Railway bucket.

## Railway setup

Deploy the repository as a Dockerfile service with **one replica** and a persistent volume mounted at `/data`. Railway exposes the service on `PORT` and checks `/api/health`. Set these four service variables, then apply changes:

| Variable | What to enter |
| --- | --- |
| STUDIO_PASSWORD | A long, unique password for the shared producer workspace |
| OPENAI_API_KEY | An OpenAI project key with access to the configured editorial model |
| ELEVENLABS_API_KEY | An ElevenLabs key with Text to Speech access. Enable Voices read and write for cloning |
| FAL_KEY | A fal.ai key with credits for images, video generation and Topaz interpolation |

The production API stays locked until a password is set. This deployment is one shared producer workspace. People given its password can access its films and use its configured provider accounts.

Optional settings: `STUDIO_EDITOR_MODEL` defaults to `gpt-6.3-astra`. `STUDIO_SPEECH_MODEL` defaults to `eleven_v4`. The old default and warm voice ID overrides are ignored so only the curated voices and confirmed clones are used. `STUDIO_IMAGE_MODEL`, `STUDIO_SCENE_MODEL`, `STUDIO_SYNC_MODEL` and `STUDIO_MOTION_MODEL` accept schema-compatible fal endpoint IDs. The service stores files under `STUDIO_DATA` (default in Docker: `/data/studio`). Private bucket archival uses `STUDIO_S3_ENDPOINT`, `STUDIO_S3_BUCKET`, `STUDIO_S3_REGION`, `STUDIO_S3_ACCESS_KEY_ID` and `STUDIO_S3_SECRET_ACCESS_KEY` as Railway bucket variable references.

## Develop

With Python 3.12, Node 22.12+, FFmpeg, ffprobe and Chromium installed:

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
npm ci
npm run build
.venv/bin/python run.py
```

Open http://127.0.0.1:3000. The local storyboard editor remains under **Storyboard editor**. Chat accepts a script without provider keys and explains which services need connecting. Run the backend suite with `python -m unittest discover -s tests -v` and the chat and approval check with `python scripts/check_chat.py`. Provider tests use fixtures, not paid calls. A live test requires funded credentials and a consented sample to test cloning.

The original local workflow is documented in [the rough-cut guide](docs/ROUGH-CUT.md).
