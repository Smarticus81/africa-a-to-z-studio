# Africa A to Z Studio

1. Paste a script in chat, choose an African narrator, and select **Generate preview**. The studio checks the first frame, then the remaining artwork. Open any passing image under **Preview scenes**. Each card changes to **Play scene** when its animation is ready. The studio finishes the 15–30 second vertical preview and stops.
2. Watch the preview with sound. Check the accent, movement and lip sync. For another take, revise the script in chat or change the narrator and select **Generate new preview**.
3. Choose **Approve preview & make episode** to start the 6–8 minute landscape episode. Only this button approves a preview. Both cuts are downloadable MP4s with captions. The studio does not publish to social accounts.

Approval is saved against the exact preview, script, opening frame and voice. It survives restarts. A changed script, opening frame or narrator needs a fresh preview. Starting a new preview retires the previous pending version. Incomplete jobs from the earlier automatic workflow are archived with their existing files.

## Your workspace

Use **Productions** to switch films. On a phone, use the menu in the top left. Chat shows the last two exchanges and a **Show earlier messages** button for older conversations. Select a script in the conversation to read that version or choose **Edit script** to change the current one. Enter sends a message and Shift + Enter adds a line. Draft messages stay with each film until you leave or lock the studio.

**Videos** shows one production at a time. Choose **Versions** to open an older comparison, lip sync test or preview. Download the selected video using **Download MP4**. On phones, switch between **Chat** and **Videos**. Before the first render the video tab is called **Make preview**.

## Production

**Opening frame** lets you save a 9:16 portrait for a specific film. Use a JPEG, PNG or WebP up to 12 MB with a short side of at least 512 pixels. Choose a clear, near-frontal face with the mouth unobstructed. The studio checks for blank frames and panels locally. It saves the portrait on the private volume. Each production keeps its own copy. On a new preview or comparison, the editor uses the portrait for planning. A rejected portrait pauses the job for your review. It is never silently redrawn.

**Test first line** appears in **Opening frame** if this script and narrator have a completed comparison with saved audio. This sends the portrait and an existing recording of up to eight seconds to [Sync 3](https://fal.ai/models/fal-ai/sync-lipsync/v3/image-to-video) through fal. It uses one paid animation request and skips new narration, interpolation and the other shots. You can download the result. This test cannot start an episode.

**Compare Scene 1** makes a separate 20-second test of the first numbered, single-speaker scene. It treats the script as a guide. Gemini Omni Flash 1.2 and Veo 3.1 get the same three checked starting images, direction and timing. Nano Banana Pro creates any frames still needed. Each line is paced once, then [Sync 3](https://fal.ai/models/fal-ai/sync-lipsync/v3) animates both takes against that exact WAV before export. A sync failure stops the edit. The test uses credits for artwork, review, narration, six eight-second source clips and six lip-sync passes. Download individual 1080p edits or compare them side by side. A comparison cannot start an episode. Older exports retain their original mouth animation.

The built-in narrators are Sekou, Thandi and Danny from [ElevenLabs’ African accent collection](https://elevenlabs.io/text-to-speech/african-accent). These community voices require a paid plan with Voice Library API access. If a voice is unavailable, add the selected narrator to My Voices or choose another supported voice. The studio never substitutes a generic voice.

If ElevenLabs explicitly declines a built-in voice on plan grounds, the studio requests the same Eleven v4 voice ID via fal. Speech and any necessary caption alignment then use fal credits. This route is saved for that production, including the episode after approval. It does not apply to clones, authentication errors, spending limits or ambiguous failures.

For **Add a voice clone**, upload clean speech, confirm the speaker’s permission and confirm their distinct African accent. ElevenLabs receives the sample and keeps the clone in your account. The Railway volume does not retain the original recording. Complete any verification ElevenLabs requires. Confirm the accent of earlier clones in the same dialog before using them again. The producer judges accent by ear.

### How the artwork stays consistent

The editor writes separate instructions for a single still and the movement that follows. It assigns stable IDs to the cast and locations, records clothing and physical features, and defines the palette, lighting and layout. The first shot establishes the lead in a sculpted 3D style with tactile textures and directional lighting. Unless you supply a portrait, Midjourney supplies the opening frame and new settings without a returning character. Nano Banana Pro uses the checked first appearances of returning people and places as reference images for subsequent compositions. The episode reuses the preview’s saved designs and reference images.

The first image has to pass before any other preview artwork starts. Local checks inspect resolution, aspect ratio, blank images and full-width or full-height seams. An OpenAI vision review checks composition, hands, faces, visibility of the mouth, room for captions, style and continuity. The studio gives a rejected still one corrective attempt and pauses on a second failure. A resume reuses the saved decisions. A new take uses new credits. No preview narration or animation starts until every still passes. Earlier previews remain viewable and need a new checked take before episode approval.

### What gets animated

ElevenLabs provides timed narration. The worker measures the speech, revises length if needed and adjusts pace within a bounded range. The worker uses the same 48 kHz PCM recording for Sync 3 portrait animation and the final audio. It checks the video track’s start time and duration against the recording. Timing checks alone cannot establish whether each mouth shape is correct. Veo 3.1 animates action shots at 1080p using the checked image, with model audio off. Longer actions continue from the preceding final pose. The worker checks two frames of each source clip against its starting image for character changes and visual defects before requesting Topaz Aion interpolation. Automated checks sample the result and can miss problems. Review the complete preview with sound.

Up to four independent scenes run concurrently. A shot that needs an earlier character or setting waits for its approved reference. Each scene has separate request receipts and is assembled in script order. FFmpeg encodes captions and picture together for vertical scenes, then joins the video without another picture encode. It checks dimensions, frame rate, runtime and audio alignment, and decodes each 60 fps H.264/AAC export. The vertical master is 1080×1920 and the landscape master is 1920×1080. The studio adds no music.

Plans, remote job receipts, completed scenes, and films persist on the Railway volume. Resuming a paused production reuses completed stages and known fal requests. If a submission is interrupted before a receipt is returned, the job pauses for investigation instead of silently resubmitting that scene. A repeated request to generate while a film is active reuses the active production. Starting a fresh production after completion incurs new provider charges. Each on-camera second and each cutaway can incur separate charges. Topaz interpolation adds a billed fal request per clip. The preview and the full episode are billed separately when started. Stop or limit spend in the provider dashboards. Final outputs are copied to the configured private Railway bucket.

When **Lip sync stopped** appears in Videos, read the reason shown under the video title. If Sync 3 rejected the media links, **Retry lip sync** sends fresh links for rejected shots and continues the unfinished work. This uses provider credits. Completed stages stay saved. Resuming an interrupted request only checks its existing receipt. A preview retry still stops for producer approval.

## Railway setup

Deploy the repository as a Dockerfile service with **one replica** and a persistent volume mounted at `/data`. Railway exposes the service on `PORT` and checks `/api/health`. Add the following service variables and apply the changes.

| Variable | What to enter |
| --- | --- |
| STUDIO_PASSWORD | A long, unique password for the shared producer workspace |
| OPENAI_API_KEY | An OpenAI project key with access to the configured editorial model |
| ELEVENLABS_API_KEY | An ElevenLabs key with Text to Speech access. Enable Voices read and write for cloning |
| FAL_KEY | A fal.ai key with credits for Nano Banana Pro, Veo 3.1, Gemini Omni Flash, Sync 3 and Topaz |
| STUDIO_S3_ENDPOINT, STUDIO_S3_BUCKET, STUDIO_S3_REGION, STUDIO_S3_ACCESS_KEY_ID, STUDIO_S3_SECRET_ACCESS_KEY | Reference the private Railway bucket's HTTPS endpoint, bucket name, region and credentials for Sync 3 media delivery and final exports |
| MIDJOURNEY_MCP_URL | HTTPS Streamable HTTP endpoint of a trusted Midjourney MCP service |
| MIDJOURNEY_MCP_TOKEN | Bearer token, only if required by the MCP service |

The production API stays locked until a password is set. This deployment is one shared producer workspace. People given its password can access its films and use its configured provider accounts.

### Midjourney connection

Use a server authorized for your account and artwork. It receives art direction and may receive reference images. Check the server’s privacy settings before using unpublished material. Put credentials in Railway only. An empty endpoint leaves Midjourney disconnected. If only Midjourney is missing, **Generate preview** shows a choice of artwork provider. Choose **Generate with Nano Banana + Veo** to explicitly use Nano Banana Pro for all images in this production. A failed Midjourney request never switches providers automatically.

The MCP client discovers `midjourney_imagine`, `imagine` or `generate_image`. Set `MIDJOURNEY_MCP_TOOL` for a different creation tool. The tool must accept `prompt` and may use `aspect_ratio` or `aspectRatio`. It must return one usable image as MCP image content, base64, an HTTPS URL, an image list or a task ID. A contact sheet fails review. For asynchronous jobs, set `MIDJOURNEY_MCP_STATUS_TOOL` to the read-only status tool (default `get_task`) accepting `task_id`, `job_id`, `taskId` or `id`. Downloads allow only the configured MCP hostname, `cdn.midjourney.com`, `images.midjourney.com` and any trusted hosts explicitly listed in `MIDJOURNEY_IMAGE_HOSTS` (comma-separated). Media downloads do not receive the MCP bearer token.

### Optional settings

`STUDIO_SCENE_CONCURRENCY` defaults to 4. Lower it to 1–3 if your account has tighter request limits. `STUDIO_EDITOR_MODEL` defaults to `gpt-6.3-astra`. `STUDIO_VISION_MODEL` defaults to the editor model and must support high-detail image input with JSON responses. `STUDIO_SPEECH_MODEL` defaults to `eleven_v4`. `STUDIO_IMAGE_MODEL`, `STUDIO_SCENE_MODEL`, `STUDIO_SYNC_MODEL` and `STUDIO_MOTION_MODEL` accept schema-compatible fal endpoints for Nano Banana Pro, its edit endpoint, presenter animation and Veo image-to-video respectively. Presenter animation defaults to `fal-ai/sync-lipsync/v3/image-to-video`. The optional Kling Avatar override also receives a motion prompt. Provider calls, including image reviews and corrections, can consume credits.

The service stores files under `STUDIO_DATA` (default in Docker: `/data/studio`). Sync 3 requires downloadable files. The worker stages the original picture and recording under random keys in `sync-inputs/`, checks a signed GET for each, then sends fal links that expire in two hours. It requests deletion when it receives the result or a definitive rejection. An interruption can leave private copies in this folder after links expire.

## Develop

With Python 3.12, Node 22.12+, FFmpeg, ffprobe and Chromium installed:

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
npm ci
npm run build
.venv/bin/python run.py
```

Open http://127.0.0.1:3000. The production build opens directly into chat, including from old storyboard bookmarks. The independent rough-cut editor remains available in local development only. Chat accepts a script without provider keys and explains which services need connecting. Run the backend suite with `python -m unittest discover -s tests -v` and the chat checks with `python scripts/check_chat.py` and `python scripts/check_history.py`. Provider tests use fixtures, not paid calls. A live test requires funded credentials and a consented sample to test cloning.

The original local workflow is documented in [the rough-cut guide](docs/ROUGH-CUT.md).
