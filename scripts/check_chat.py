"""Check the chat-first workflow against a temporary local workspace."""

import hashlib
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]


def main():
    with tempfile.TemporaryDirectory() as work:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        env = {
            **os.environ,
            "STUDIO_DATA": work,
            "STUDIO_PASSWORD": "local-ui-fixture",
            "OPENAI_API_KEY": "",
            "ELEVENLABS_API_KEY": "",
            "FAL_KEY": "",
            "MIDJOURNEY_MCP_URL": "",
        }
        server = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "studio.api:create_app",
                "--factory",
                "--port",
                str(port),
            ],
            cwd=ROOT,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        url = f"http://127.0.0.1:{port}"
        try:
            with httpx.Client(trust_env=False) as client:
                for _ in range(100):
                    try:
                        if client.get(url + "/api/health").is_success:
                            break
                    except httpx.ConnectError:
                        pass
                    time.sleep(0.1)
            with sync_playwright() as p:
                browser = p.chromium.launch(
                    executable_path=shutil.which("chromium"), args=["--no-sandbox"]
                )
                page = browser.new_page(viewport={"width": 1280, "height": 800})
                errors = []
                page.on("pageerror", lambda exc: errors.append(str(exc)))
                page.goto(url)
                page.get_by_label("Studio password").fill("local-ui-fixture")
                page.get_by_role("button", name="Open studio").click()
                expect(
                    page.get_by_role("heading", name="What’s your story?")
                ).to_be_visible()
                (ROOT / "test-results").mkdir(exist_ok=True)
                page.screenshot(path=str(ROOT / "test-results/chat-desktop.png"))
                page.get_by_label("Message the producer").fill(
                    "A story about the forests and rivers of the Congo Basin."
                )
                page.get_by_label("Send message").click()
                expect(
                    page.get_by_role("button", name="Generate preview")
                ).to_be_visible()
                expect(
                    page.get_by_label("Narrator voice").locator("option")
                ).to_have_count(4)
                page.get_by_label("Narrator voice").select_option("warm")
                page.get_by_role("button", name="Generate preview").click()
                expect(
                    page.get_by_text("Your script is ready. Connect", exact=False)
                ).to_be_visible()
                page.reload()
                expect(page.get_by_label("Narrator voice")).to_have_value("warm")
                page.get_by_role("button", name="Edit script").click()
                page.get_by_label("Edit script text").fill(
                    "A revised story about the Congo Basin."
                )
                page.get_by_role("button", name="Save script").click()
                expect(
                    page.get_by_role(
                        "heading", name="A revised story about the Congo Basin."
                    )
                ).to_be_visible()
                page.get_by_label("Narrator voice").select_option("add")
                expect(
                    page.get_by_role("button", name="Create narrator")
                ).to_be_disabled()
                page.get_by_role("button", name="Close", exact=True).click()

                # Show the opt-in rendered when only Midjourney is missing.
                def without_mcp(route):
                    response = route.fetch()
                    data = response.json()
                    data["missing"] = ["Midjourney"]
                    route.fulfill(response=response, json=data)

                page.route("**/api/films", without_mcp)
                page.reload()
                page.get_by_role("button", name="Generate preview").click()
                expect(
                    page.get_by_role("button", name="Generate with Nano Banana + Veo")
                ).to_be_enabled()
                page.get_by_role("button", name="Close", exact=True).click()
                page.unroute("**/api/films", without_mcp)
                # Seed the temporary workspace as if the worker had finished a preview.
                # The approval button and the queue transition use the real HTTP API.
                job = "a" * 32
                folder = Path(work) / "productions" / job
                folder.mkdir()
                movie = folder / "short.mp4"
                subprocess.run(
                    [
                        "ffmpeg",
                        "-v",
                        "error",
                        "-f",
                        "lavfi",
                        "-i",
                        "color=c=navy:s=180x320:r=60",
                        "-t",
                        "15",
                        "-c:v",
                        "libx264",
                        "-threads",
                        "1",
                        str(movie),
                    ],
                    check=True,
                )
                (folder / "short.vtt").write_text("WEBVTT\n\n")
                shot = folder / "short/edit-0/shot-01"
                shot.mkdir(parents=True)
                (folder / "short/active.json").write_text('{"edit":"edit-0","count":4}')
                subprocess.run(
                    [
                        "ffmpeg",
                        "-v",
                        "error",
                        "-i",
                        str(movie),
                        "-frames:v",
                        "1",
                        str(shot / "art.jpg"),
                    ],
                    check=True,
                )
                (shot / "segment.mp4").hardlink_to(movie)
                for n in range(2, 5):
                    other = shot.parent / f"shot-{n:02}"
                    other.mkdir()
                    for name in ("art.jpg", "segment.mp4"):
                        (other / name).hardlink_to(shot / name)
                with sqlite3.connect(Path(work) / "project.sqlite") as db:
                    db.execute(
                        "INSERT INTO productions SELECT ?,id,brief,voice,'awaiting_approval','Preview ready for review',NULL,1 FROM films",
                        (job,),
                    )
                    db.execute(
                        "INSERT INTO art_jobs VALUES (?, 'midjourney')",
                        (job,),
                    )
                    db.execute(
                        "INSERT INTO production_reviews VALUES (?,?,?,NULL)",
                        (
                            job,
                            "BcpjRWrYhDBHmOnetmBl",
                            hashlib.sha256(movie.read_bytes()).hexdigest(),
                        ),
                    )
                page.reload()
                approve = page.get_by_role(
                    "button", name="Approve preview & make episode"
                )
                expect(approve).to_be_visible()
                # Replacing the opening requires a matching preview. Clearing
                # the replacement restores the original approval conditions.
                portrait = Path(work) / "frame.jpg"
                subprocess.run(
                    [
                        "ffmpeg",
                        "-v",
                        "error",
                        "-f",
                        "lavfi",
                        "-i",
                        "gradients=s=540x960:c0=black:c1=white:x0=0:y0=0:x1=539:y1=959",
                        "-frames:v",
                        "1",
                        str(portrait),
                    ],
                    check=True,
                )
                page.get_by_role("button", name="Opening frame").click()
                modal = page.get_by_role("dialog", name="Opening frame")
                modal.locator('input[type="file"]').set_input_files(portrait)
                modal.get_by_role("button", name="Save opening frame").click()
                expect(modal.get_by_alt_text("Saved opening frame")).to_be_visible()
                expect(approve).to_have_count(0)
                modal.get_by_role("button", name="Remove saved frame").click()
                expect(modal.get_by_alt_text("Saved opening frame")).to_have_count(0)
                modal.get_by_role("button", name="Close", exact=True).click()
                expect(approve).to_be_visible()
                expect(page.locator("video")).to_have_count(1)
                page.get_by_role("button", name="Scene 1 Play scene").click()
                expect(
                    page.get_by_role("dialog", name="Preview scene 1").locator("video")
                ).to_be_visible()
                page.get_by_role("button", name="Close scene").click()
                expect(approve).to_be_enabled()
                page.get_by_label("Narrator voice").select_option("default")
                expect(approve).to_have_count(0)
                page.get_by_label("Narrator voice").select_option("warm")
                expect(approve).to_be_enabled()
                page.locator(".cz-run").screenshot(
                    path=str(ROOT / "test-results/chat-approval.png")
                )
                page.set_viewport_size({"width": 390, "height": 844})
                expect(approve).to_be_visible()
                assert page.evaluate(
                    "document.documentElement.scrollWidth <= innerWidth"
                )
                page.locator(".cz-run").screenshot(
                    path=str(ROOT / "test-results/chat-review-mobile.png")
                )
                approve.click()
                expect(approve).to_have_count(0)
                expect(
                    page.get_by_text("Preview approved · Preparing full episode")
                ).to_be_visible()
                page.reload()
                expect(
                    page.get_by_text("Preview approved · Preparing full episode")
                ).to_be_visible()
                page.get_by_label("Open navigation").click()
                expect(
                    page.get_by_role("button", name="New production")
                ).to_be_visible()
                page.get_by_role("button", name="New production").click()
                page.screenshot(path=str(ROOT / "test-results/chat-mobile.png"))
                assert page.evaluate(
                    "document.documentElement.scrollWidth <= innerWidth"
                )
                assert not errors, errors
                browser.close()
            print(
                "PASS: login, script, voice choice, generation setup, refresh, revision, clone consent, review, explicit approval, mobile layout."
            )
        finally:
            server.terminate()
            server.wait(timeout=10)


if __name__ == "__main__":
    main()
