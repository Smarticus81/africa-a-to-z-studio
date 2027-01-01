"""Explain rejected lip-sync requests without exposing provider payloads."""

import logging
import re

logger = logging.getLogger(__name__)
LEGACY_LINK_ERROR = "Sync 3 couldn’t use a media link. Check how the studio supplied the picture and recording."

# Only these diagnostic words may be logged. Provider responses can echo
# media, input URLs, credentials, or the full request body.
_TERMS = frozenset(
    """
    audio video image portrait url uri data https http base64 format file
    fetch fetching download downloading upload failed error invalid unsupported
    type input validation required missing value resolve access accessible
    size big large maximum minimum small long short duration seconds resolution
    height width dimensions pixels aspect ratio even multiple divisible
    codec wav mp3 jpeg png channels sample rate mono stereo decode decoding
    content policy safety violation nsfw flagged moderation filter sensitive
    detected detection no face faces found visible detect human person single
    track speech silent silence speaker lips mouth talking confidence
    timeout timed internal server processing generation model unavailable
    credits insufficient balance limit quota exceeded billing expired
    unprocessable entity request parameters prohibited blocked rejected
    bad provider inference media processing generation downstream task
    load loading read parsing parse valid supported public link urls
    corrupted unable allowed failed to limit capped queue sync
""".split()  # noqa: SIM905
)


def validation_terms(response):
    try:
        body = response.json()
    except ValueError:
        return set()
    if not isinstance(body, dict):
        return set()
    terms = set()

    def inspect(item, depth=0):
        if depth > 4:
            return
        if isinstance(item, dict):
            for key in (
                "detail",
                "loc",
                "type",
                "msg",
                "message",
                "error",
                "code",
                "reason",
                "error_type",
            ):
                if key in item:
                    inspect(item[key], depth + 1)
        elif isinstance(item, list):
            for value in item[:10]:
                inspect(value, depth + 1)
        elif isinstance(item, str):
            # Ignore embedded references, including inline data URLs.
            clean = re.sub(r"(?:https?://|data:)\S+", "", item[:3000].lower())
            terms.update(_TERMS.intersection(re.findall(r"[a-z]+", clean)))

    inspect(body)
    return terms


def sync_rejection(response):
    terms = validation_terms(response)
    if (
        terms & {"safety", "nsfw", "moderation", "flagged", "sensitive", "prohibited"}
        or {"content", "policy"} <= terms
    ):
        reason = "safety"
        message = "The provider’s safety check declined this shot. Review the original material and the provider’s content rules."
    elif terms & {"face", "faces", "mouth"}:
        reason = "face"
        message = "Sync 3 couldn’t use the speaking face. Choose one clear, well-lit face looking toward the camera, with the entire mouth visible."
    elif terms & {"credits", "balance", "billing", "quota"}:
        reason = "billing"
        message = "The provider reported a billing or usage limit. Check the fal account before trying again."
    elif terms & {"duration", "seconds"}:
        reason = "duration"
        message = (
            "Sync 3 rejected the clip length. Check the length of the recorded line."
        )
    elif terms & {
        "dimensions",
        "resolution",
        "height",
        "width",
        "pixels",
        "ratio",
        "divisible",
    }:
        reason = "dimensions"
        message = "Sync 3 rejected the picture dimensions. Use a vertical 9:16 image for the opening frame."
    elif terms & {
        "url",
        "uri",
        "download",
        "downloading",
        "fetch",
        "fetching",
        "base64",
        "accessible",
        "https",
    }:
        reason = "media_delivery"
        message = "Sync 3 couldn’t read the picture or recording. A retry will create fresh, temporary links to the saved files."
    elif terms & {"speech", "silent", "silence", "audio", "wav", "mp3", "speaker"}:
        reason = "audio"
        message = "Sync 3 couldn’t process the audio. Check the recorded line for clear speech and a supported file format."
    elif terms & {"image", "portrait", "jpeg", "png"}:
        reason = "image"
        message = "Sync 3 couldn’t process the opening image. Check that it is a readable JPEG, PNG or WebP."
    else:
        reason = "unspecified"
        message = "Sync 3 rejected this request without a specific cause the studio could identify. Check the request in fal history."
    logger.warning(
        "Sync 3 rejected HTTP 422 category=%s signals=%s",
        reason,
        ",".join(sorted(terms)) or "none",
    )
    return reason, message
