"""Check the chat-first workflow against a temporary local workspace."""

import os
import shutil
import socket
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
                    page.get_by_role("button", name="Generate both videos")
                ).to_be_visible()
                page.get_by_label("Narrator voice").select_option("warm")
                page.get_by_role("button", name="Generate both videos").click()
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
                page.set_viewport_size({"width": 390, "height": 844})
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
                "PASS: password login, save script, voice choice, generation setup feedback, refresh, revise, clone consent dialog, mobile layout."
            )
        finally:
            server.terminate()
            server.wait(timeout=10)


if __name__ == "__main__":
    main()
