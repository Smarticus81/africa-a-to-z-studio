"""Server-side, single-image Midjourney client for a configured Streamable HTTP MCP."""

import asyncio
import base64
import json
import os
import re
from urllib.parse import urlsplit

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from .providers import ProductionError, atomic_file, json_file, save_json

MAX_IMAGE = 20 * 1024 * 1024
PENDING = {"pending", "running", "processing", "queued", "in_progress", "submitted"}


def endpoint():
    address = os.getenv("MIDJOURNEY_MCP_URL", "").strip()
    parsed = urlsplit(address)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.fragment
    ):
        raise ProductionError(
            "Connect a trusted HTTPS Midjourney MCP server in Studio connections."
        )
    return address


def image_url(address):
    parsed = urlsplit(address)
    hosts = {
        urlsplit(endpoint()).hostname,
        "cdn.midjourney.com",
        "images.midjourney.com",
    }
    hosts.update(
        h.strip().lower()
        for h in os.getenv("MIDJOURNEY_IMAGE_HOSTS", "").split(",")
        if h.strip()
    )
    if (
        parsed.scheme != "https"
        or parsed.hostname not in hosts
        or parsed.username
        or parsed.password
        or parsed.port not in (None, 443)
    ):
        raise ProductionError(
            "Midjourney returned an unapproved download address. Check MIDJOURNEY_IMAGE_HOSTS."
        )
    return address


def unpack(result):
    if result.isError:
        raise ProductionError(
            "Midjourney declined the request. Check the MCP account and image history."
        )
    data = result.structuredContent or {}
    for item in result.content:
        if item.type == "image":
            return {"base64": item.data}
        if item.type == "text" and not data:
            try:
                decoded = json.loads(item.text)
            except ValueError:
                decoded = item.text.strip()
            if isinstance(decoded, dict):
                data = decoded
            elif isinstance(decoded, str) and re.fullmatch(r"https://\S+", decoded):
                data = {"url": decoded}
    # FastMCP can wrap a scalar or list return value in a "result" object.
    result_value = data.get("result")
    if isinstance(result_value, dict):
        return {**data, **result_value}
    if isinstance(result_value, list):
        return {**data, "images": result_value}
    if isinstance(result_value, str) and result_value.startswith("https://"):
        return {**data, "image_url": result_value}
    return data


def extract(data):
    if str(data.get("status", "")).lower() in {
        "failed",
        "error",
        "cancelled",
        "canceled",
    }:
        raise ProductionError(
            "Midjourney could not complete this still. Review the request in your MCP account."
        )
    job = (
        data.get("task_id")
        or data.get("job_id")
        or data.get("taskId")
        or data.get("id")
    )
    if job and str(data.get("status", "")).lower() in PENDING:
        return {"task": str(job)}
    if data.get("base64"):
        return {"base64": data["base64"]}
    images = data.get("images") or data.get("image_urls") or []
    value = (
        images[0]
        if images
        else data.get("image_url") or data.get("imageUrl") or data.get("url")
    )
    if isinstance(value, dict):
        value = value.get("url")
    if isinstance(value, str):
        return {"url": image_url(value)}
    if job:
        return {"task": str(job)}
    raise ProductionError(
        "Midjourney returned no usable image or task ID. Check the MCP tool's output format."
    )


def arguments(tool, prompt, ratio, reference):
    schema = tool.inputSchema
    props = schema.get("properties", {})
    if "prompt" not in props:
        raise ProductionError(
            "The configured Midjourney creation tool must accept prompt."
        )
    result = {}
    if "aspect_ratio" in props:
        result["aspect_ratio"] = ratio
    elif "aspectRatio" in props:
        result["aspectRatio"] = ratio
    else:
        prompt += " --ar " + ratio
    if reference:
        if "reference_image_base64" in props:
            result["reference_image_base64"] = base64.b64encode(
                reference.read_bytes()
            ).decode()
        else:
            source = reference.with_suffix(".source.json")
            if source.is_file():
                url = image_url(json_file(source)["url"])
                # Never append a signed download link to a public text prompt.
                ref_key = next(
                    (
                        k
                        for k in (
                            "omni_reference",
                            "reference_image_url",
                            "character_reference_url",
                        )
                        if k in props
                    ),
                    None,
                )
                if ref_key:
                    result[ref_key] = url
                elif (
                    not urlsplit(url).query
                    and urlsplit(url).hostname == "cdn.midjourney.com"
                ):
                    prompt += " --oref " + url
    result["prompt"] = prompt
    if set(schema.get("required", [])) - result.keys():
        raise ProductionError(
            "The configured Midjourney tool needs extra inputs. Check its MCP schema."
        )
    return result


async def request_image(prompt, ratio, output, reference, tick):
    address = endpoint()
    token = os.getenv("MIDJOURNEY_MCP_TOKEN", "").strip()
    headers = {"Authorization": "Bearer " + token} if token else {}
    receipt = output.with_suffix(".receipt.json")
    pending = output.with_suffix(".sending")
    if not receipt.exists() and pending.exists():
        raise ProductionError(
            "The Midjourney request was interrupted. Check its history before starting another take."
        )
    state = json_file(receipt) if receipt.exists() else {}
    if not state.get("url"):
        failure = None
        async with (
            httpx.AsyncClient(
                headers=headers, timeout=180, follow_redirects=False
            ) as client,
            streamable_http_client(address, http_client=client) as (reader, writer, _),
            ClientSession(reader, writer) as session,
        ):
            # Keep expected application errors outside the SDK's task groups.
            try:
                await session.initialize()
                catalog = {t.name: t for t in (await session.list_tools()).tools}
                if not state:
                    selected = os.getenv("MIDJOURNEY_MCP_TOOL")
                    names = (
                        [selected]
                        if selected
                        else ["midjourney_imagine", "imagine", "generate_image"]
                    )
                    tool = next((catalog[n] for n in names if n in catalog), None)
                    if not tool:
                        raise ProductionError(
                            "Set MIDJOURNEY_MCP_TOOL to the server's image creation tool."
                        )
                    payload = arguments(tool, prompt, ratio, reference)
                    tick()
                    pending.touch(exist_ok=False)
                    state = extract(unpack(await session.call_tool(tool.name, payload)))
                    if "base64" not in state:
                        save_json(receipt, state)
                        pending.unlink(missing_ok=True)
                if state.get("task"):
                    name = os.getenv("MIDJOURNEY_MCP_STATUS_TOOL", "get_task")
                    poll = catalog.get(name)
                    fields = poll.inputSchema.get("properties", {}) if poll else {}
                    key = next(
                        (
                            k
                            for k in ("task_id", "job_id", "taskId", "id")
                            if k in fields
                        ),
                        None,
                    )
                    if not key or name in {
                        os.getenv("MIDJOURNEY_MCP_TOOL"),
                        "imagine",
                        "midjourney_imagine",
                        "generate_image",
                    }:
                        raise ProductionError(
                            "Set MIDJOURNEY_MCP_STATUS_TOOL to the read-only task lookup tool and resume."
                        )
                    for _ in range(180):
                        tick()
                        result = unpack(
                            await session.call_tool(name, {key: state["task"]})
                        )
                        if str(result.get("status", "")).lower() not in PENDING:
                            resolved = extract(result)
                            if not resolved.get("task"):
                                state = resolved
                                if "url" in state:
                                    save_json(receipt, state)
                                break
                        await asyncio.sleep(5)
                    else:
                        raise ProductionError(
                            "Midjourney is still working. Resume to check the saved request."
                        )
            except ProductionError as exc:
                failure = exc
        if failure:
            raise failure
    if "base64" in state:
        if len(state["base64"]) > MAX_IMAGE * 4 // 3 + 4:
            raise ProductionError("The returned image exceeds 20 MB.")
        raw = base64.b64decode(state["base64"], validate=True)
    else:
        url = image_url(state["url"])
        # Isolate the image client from MCP authentication headers.
        async with (
            httpx.AsyncClient(timeout=90, follow_redirects=False) as public,
            public.stream("GET", url) as response,
        ):
            if response.status_code != 200:
                raise ProductionError(
                    "Could not download the saved Midjourney image. Check its availability."
                )
            raw = bytearray()
            async for chunk in response.aiter_bytes():
                raw.extend(chunk)
                if len(raw) > MAX_IMAGE:
                    raise ProductionError("The returned image exceeds 20 MB.")
        save_json(output.with_suffix(".source.json"), {"url": url})
    atomic_file(output, raw)
    pending.unlink(missing_ok=True)


def imagine(prompt, ratio, output, reference, tick):
    if output.exists():
        return
    try:
        asyncio.run(request_image(prompt, ratio, output, reference, tick))
    except ProductionError:
        raise
    except Exception:  # noqa: BLE001 - never surface SDK errors containing private endpoints
        raise ProductionError(
            "Midjourney MCP did not complete the still. Check the server, permissions and job history before resuming."
        ) from None
