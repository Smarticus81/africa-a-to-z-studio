"""Give Sync 3 temporary HTTPS access to exactly the files in a shot."""

import base64
import io
import logging
import os
import re
import uuid
import wave
from urllib.parse import urlparse

import httpx

logger = logging.getLogger(__name__)
TTL = 2 * 60 * 60
FIELDS = {"image_url": ("image/jpeg", "jpg"), "audio_url": ("audio/wav", "wav")}


class MediaLinkError(Exception):
    pass


def check_storage():
    """Verify the storage path once when upgrading an old inline-media rejection."""
    sample = io.BytesIO()
    with wave.open(sample, "wb") as audio:
        audio.setparams((1, 2, 48000, 0, "NONE", ""))
        audio.writeframes(bytes(96))
    uri = "data:audio/wav;base64," + base64.b64encode(sample.getvalue()).decode()
    try:
        _, keys = stage({"audio_url": uri})
    except MediaLinkError:
        return
    release(keys)
    logger.warning("Sync 3 private storage check passed with synthetic audio")


def storage_client():
    import boto3
    from botocore.config import Config

    endpoint = os.environ["STUDIO_S3_ENDPOINT"]
    if urlparse(endpoint).scheme != "https":
        raise MediaLinkError("Private storage requires an HTTPS endpoint.")
    return boto3.client(
        "s3",
        endpoint_url=endpoint,
        region_name=os.environ["STUDIO_S3_REGION"],
        aws_access_key_id=os.environ["STUDIO_S3_ACCESS_KEY_ID"],
        aws_secret_access_key=os.environ["STUDIO_S3_SECRET_ACCESS_KEY"],
        config=Config(
            signature_version="s3v4",
            s3={"addressing_style": "virtual"},
            request_checksum_calculation="when_required",
            connect_timeout=8,
            read_timeout=30,
            retries={"max_attempts": 2},
        ),
    )


def release(keys):
    """Best effort. Storage downtime must never cause a second paid submission."""
    if not keys:
        return
    try:
        client = storage_client()
        for key in keys:
            if re.fullmatch(r"sync-inputs/[a-f0-9]{32}\.(jpg|wav)", key):
                client.delete_object(Bucket=os.environ["STUDIO_S3_BUCKET"], Key=key)
    except Exception as exc:  # noqa: BLE001 - signing errors can include credentials
        logger.warning(
            "Temporary Sync 3 object cleanup failed (%s)", type(exc).__name__
        )


def stage(payload):
    """Do not send credentials, inline data or storage write access to fal."""
    inputs = dict(payload)
    keys = []
    try:
        client = storage_client()
        for field, (mime, extension) in FIELDS.items():
            if field not in inputs:
                continue
            value = inputs[field]
            if value.startswith("https://"):
                continue
            header, _, data = value.partition(",")
            if header != f"data:{mime};base64" or not data:
                raise MediaLinkError("The lip sync file has an unsupported format.")
            body = base64.b64decode(data, validate=True)
            key = f"sync-inputs/{uuid.uuid4().hex}.{extension}"
            params = {"Bucket": os.environ["STUDIO_S3_BUCKET"], "Key": key}
            keys.append(key)
            client.put_object(**params, Body=body, ContentType=mime)
            url = client.generate_presigned_url(
                "get_object", Params=params, ExpiresIn=TTL, HttpMethod="GET"
            )
            if urlparse(url).scheme != "https":
                raise MediaLinkError("Private storage did not return an HTTPS link.")
            # Test the same link with no studio credentials before spending credits.
            with httpx.stream(
                "GET", url, headers={"Range": "bytes=0-0"}, timeout=15
            ) as response:
                if (
                    response.status_code not in (200, 206)
                    or next(response.iter_bytes(1), b"") != body[:1]
                ):
                    raise MediaLinkError(
                        "The temporary media link failed its download check."
                    )
            inputs[field] = url
        return inputs, keys
    except Exception as exc:  # noqa: BLE001 - never echo signed URLs or provider credentials
        release(keys)
        logger.warning("Sync 3 media link check failed (%s)", type(exc).__name__)
        raise MediaLinkError(
            "The studio couldn’t share this shot through private storage. No new lip sync request was sent. Check the Railway bucket connection, then resume."
        ) from None
