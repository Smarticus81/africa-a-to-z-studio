# Africa A to Z Studio

1. Paste a script in chat, choose an African narrator, and select **Generate preview**. The studio checks the first painting, then the remaining artwork. Open any passing image under **Preview scenes**. Each card changes to **Play scene** when its animation is ready. The studio finishes the 15–30 second vertical preview and stops.
2. Watch the preview with sound. Check the accent, movement and lip sync. For another take, revise the script in chat or change the narrator and select **Generate new preview**.
3. Choose **Approve preview & make episode** to start the 6–8 minute landscape episode. Only this button approves a preview. Both cuts are downloadable MP4s with captions. The studio does not publish to social accounts.

Approval is saved against the exact preview, script and voice. It survives restarts. A changed script or narrator needs a fresh preview. Starting a new preview retires the previous pending version. Incomplete jobs from the earlier automatic workflow are archived with their existing files.

## Production

**Compare Scene 1** creates a separate 20-second test of the first numbered, single-speaker scene. The studio uses your script as a creative guide, allows natural phrasing and gestures, makes three Nano Banana Pro paintings and reviews each before any animation. Both Gemini Omni Flash 1.2 and Veo 3.1 receive the same three starting images, directions and timing through fal. This uses credits for six eight-second source clips, plus artwork, review and narration. The studio trims both edits to the same 20 seconds and replaces model sound with your selected African narrator. The actors receive spoken cues. The comparison preserves their original facial animation so lip timing can vary. It skips Topaz interpolation and the presenter replacement pass. Download the two individual 1080p edits or play them side by side. This test has no episode approval action.

The built-in narrators are Sekou, Thandi and Danny from [ElevenLabs’ African accent collection](https://elevenlabs.io/text-to-speech/african-accent). These community voices require a paid plan with Voice Library API access. If a voice is unavailable, add the selected narrator to My Voices or choose another supported voice. The studio never substitutes a generic voice.

If ElevenLabs explicitly declines a built-in voice on plan grounds, the studio requests the same Eleven v4 voice ID via fal. Speech and any necessary caption alignment then use fal credits. This route is saved for that production, including the episode after approval. It does not apply to clones, authentication errors, spending limits or ambiguous failures.

For **Add a voice clone**, upload clean speech, confirm the speaker’s permission and confirm their distinct African accent. ElevenLabs receives the sample and keeps the clone in your account. The Railway volume does not retain the original recording. Complete any verification ElevenLabs requires. Confirm the accent of earlier clones in the same dialog before using them again. The producer judges accent by ear.

### How the artwork stays consistent

The editor writes separate instructions for a single still and the movement that follows. It assigns stable IDs to the cast and locations, records clothing and physical features, and defines the palette, lighting and layout. The first shot establishes the lead. Midjourney supplies the opening painting and new settings without a returning character. Nano Banana Pro uses the checked first appearances of returning people and places as reference images for subsequent compositions. The episode reuses the preview’s saved designs and reference images.

The first image has to pass before any other preview artwork starts. Local checks inspect resolution, aspect ratio, blank images and full-width or full-height seams. An OpenAI vision review checks composition, hands, faces, visibility of the mouth, room for captions, style and continuity. The studio gives a rejected still one corrective attempt and pauses on a second failure. A resume reuses the saved decisions. A new take uses new credits. No preview narration or animation starts until every still passes. Earlier previews remain viewable and need a new checked take before episode approval.

### What gets animated

ElevenLabs provides timed narration. The worker measures the speech, revises length if needed and adjusts pace within a bounded range. The same recording drives Kling Avatar v2 Pro lip sync and the final audio. Veo 3.1 animates action shots at 1080p using the checked image, with model audio off. Longer actions continue from the preceding final pose. The worker checks two frames of each source clip against its starting image for character changes and visual defects before requesting Topaz Aion interpolation. Automated checks sample the result and can miss problems. Review the complete preview with sound.

Up to four independent scenes run concurrently. A shot that needs an earlier character or setting waits for its approved reference. Each scene has separate request receipts and is assembled in script order. FFmpeg encodes captions and picture together for vertical scenes, then joins the video without another picture encode. It checks dimensions, frame rate, runtime and audio alignment, and decodes each 60 fps H.264/AAC export. The vertical master is 1080×1920 and the landscape master is 1920×1080. The studio adds no music.

Plans, remote job receipts, completed scenes, and films persist on the Railway volume. Resuming a paused production reuses completed stages and known fal requests. If a submission is interrupted before a receipt is returned, the job pauses for investigation instead of silently resubmitting that scene. A repeated request to generate while a film is active reuses the active production. Starting a fresh production after completion incurs new provider charges. Each on-camera second and each cutaway can incur separate charges. Topaz interpolation adds a billed fal request per clip. The preview and the full episode are billed separately when started. Stop or limit spend in the provider dashboards. Final outputs are copied to the configured private Railway bucket.

## Railway setup

Deploy the repository as a Dockerfile service with **one replica** and a persistent volume mounted at `/data`. Railway exposes the service on `PORT` and checks `/api/health`. Add the following service variables and apply the changes.

| Variable | What to enter |
| --- | --- |
| STUDIO_PASSWORD | A long, unique password for the shared producer workspace |
| OPENAI_API_KEY | An OpenAI project key with access to the configured editorial model |
| ELEVENLABS_API_KEY | An ElevenLabs key with Text to Speech access. Enable Voices read and write for cloning |
| FAL_KEY | A fal.ai key with credits for Nano Banana Pro, Veo 3.1, Kling and Topaz |
| MIDJOURNEY_MCP_URL | HTTPS Streamable HTTP endpoint of a trusted Midjourney MCP service |
| MIDJOURNEY_MCP_TOKEN | Bearer token, only if required by the MCP service |

The production API stays locked until a password is set. This deployment is one shared producer workspace. People given its password can access its films and use its configured provider accounts.

### Midjourney connection

Use a server authorized for your account and artwork. It receives art direction and may receive reference images. Check the server’s privacy settings before using unpublished material. Put credentials in Railway only. An empty endpoint leaves Midjourney disconnected. If only Midjourney is missing, **Generate preview** opens **Studio connections**. Choose **Generate with Nano Banana + Veo** to explicitly use Nano Banana Pro for all images in this production. A failed Midjourney request never switches providers automatically.

The MCP client discovers `midjourney_imagine`, `imagine` or `generate_image`. Set `MIDJOURNEY_MCP_TOOL` for a different creation tool. The tool must accept `prompt` and may use `aspect_ratio` or `aspectRatio`. It must return one usable image as MCP image content, base64, an HTTPS URL, an image list or a task ID. A contact sheet fails review. For asynchronous jobs, set `MIDJOURNEY_MCP_STATUS_TOOL` to the read-only status tool (default `get_task`) accepting `task_id`, `job_id`, `taskId` or `id`. Downloads allow only the configured MCP hostname, `cdn.midjourney.com`, `images.midjourney.com` and any trusted hosts explicitly listed in `MIDJOURNEY_IMAGE_HOSTS` (comma-separated). Media downloads do not receive the MCP bearer token.

### Optional settings

`STUDIO_SCENE_CONCURRENCY` defaults to 4. Lower it to 1–3 if your account has tighter request limits. `STUDIO_EDITOR_MODEL` defaults to `gpt-6.3-astra`. `STUDIO_VISION_MODEL` defaults to the editor model and must support high-detail image input with JSON responses. `STUDIO_SPEECH_MODEL` defaults to `eleven_v4`. `STUDIO_IMAGE_MODEL`, `STUDIO_SCENE_MODEL`, `STUDIO_SYNC_MODEL` and `STUDIO_MOTION_MODEL` accept schema-compatible fal endpoints for Nano Banana Pro, its edit endpoint, Kling Avatar and Veo image-to-video respectively. Provider calls, including image reviews and corrections, can consume credits.

The service stores files under `STUDIO_DATA` (default in Docker: `/data/studio`). Private bucket archival uses `STUDIO_S3_ENDPOINT`, `STUDIO_S3_BUCKET`, `STUDIO_S3_REGION`, `STUDIO_S3_ACCESS_KEY_ID` and `STUDIO_S3_SECRET_ACCESS_KEY` as Railway bucket variable references.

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
