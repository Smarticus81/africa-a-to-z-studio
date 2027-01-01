"""Exercise crowded production histories, without any real jobs or network calls."""

import shutil
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
BASE = "http://studio.test"
TITLE = "PILOT SCRIPT: THE COLOURS OF HOME"
SCRIPT = TITLE + "\n" + ("A girl tells us about her favourite colours.\n" * 400)
MESSAGES = [
    {"role": "user", "text": SCRIPT},
    {"role": "assistant", "text": "Your script is saved."},
    {"role": "user", "text": "PK\x03\x04" + "\x00" * 1000},
    {"role": "assistant", "text": "Please paste a text script."},
    {"role": "user", "text": "Let's introduce the character at the door."},
    {"role": "assistant", "text": "She’ll peek around the door before she says hello."},
    {"role": "user", "text": "Can I see the other scenes?"},
    {"role": "assistant", "text": "The scenes are available under the video. " * 14},
    {"role": "user", "text": "Make her greeting feel more playful."},
    {
        "role": "assistant",
        "text": "She’ll raise one eyebrow and pause for a beat before waving.",
    },
    {"role": "user", "text": "Compare Scene 1 with Gemini Omni Flash and Veo 3.1."},
    {
        "role": "assistant",
        "text": "I’ll use the same three shots and Thandi’s voice in both versions. This test stops after Scene 1.",
    },
]
RUN = {
    "id": "first",
    "state": "ready",
    "step": "Ready",
    "voice": "warm",
    "comparison": 1,
    "created": 1798886400,
    "outputs": ["comparison.mp4", "veo.mp4", "omni.mp4"],
    "current": 1,
    "approved_at": None,
    "scenes": [{"index": i, "status": "passed"} for i in range(1, 4)],
}
PROJECT = {
    "id": "one",
    "brief": SCRIPT,
    "opening": "example",
    "messages": MESSAGES,
    "version": 6,
    "voice": "warm",
    "runs": [
        RUN,
        dict(
            RUN,
            id="old",
            created=1798786400,
            comparison=0,
            line_test=1,
            outputs=["lip-test.mp4"],
            scenes=[],
        ),
    ],
}
DATA = {
    "/api/access": {"signedIn": True, "configured": True},
    "/api/films": {
        "voices": [
            {
                "name": "Thandi · South African",
                "id": "warm",
                "confirmed": True,
                "verification": 0,
            }
        ],
        "films": [
            {"id": "one", "title": TITLE},
            {"id": "two", "title": "A second story"},
        ],
        "missing": [],
    },
    "/api/films/one": PROJECT,
    "/api/films/two": dict(
        PROJECT,
        id="two",
        brief="A second story",
        messages=MESSAGES[:2],
        runs=[],
        opening=None,
    ),
}


def main():
    failures = []
    output = ROOT / "test-results"
    output.mkdir(exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(
            executable_path=shutil.which("chromium"), args=["--no-sandbox"]
        )
        page = browser.new_page(viewport={"width": 1280, "height": 820})
        page.on("pageerror", lambda error: failures.append(str(error)))
        retries = []

        def respond(route):
            path = route.request.url.removeprefix(BASE).split("?")[0]
            if (
                path == "/api/productions/failed/retry-sync"
                and route.request.method == "POST"
            ):
                retries.append(path)
                PROJECT["runs"][0].update(
                    state="queued", step="Retrying lip sync", error=None
                )
                return route.fulfill(json={"ok": True})
            if route.request.method != "GET":
                failures.append("Unexpected request: " + path)
                return route.abort()
            if path in DATA:
                return route.fulfill(json=DATA[path])
            if path.startswith("/api/"):
                if path.endswith((".jpg", "/opening")):
                    return route.fulfill(
                        content_type="image/svg+xml",
                        body='<svg xmlns="http://www.w3.org/2000/svg" width="90" height="160"><rect width="90" height="160" fill="#647867"/></svg>',
                    )
                return route.fulfill(status=204)
            file = ROOT / "dist" / ("index.html" if path == "/" else path.lstrip("/"))
            if file.is_file() and file.resolve().is_relative_to(ROOT / "dist"):
                return route.fulfill(path=file)
            return route.abort()

        page.route("**/*", respond)
        page.goto(BASE + "/?view=editor")

        def button(name):
            return page.get_by_role("button", name=name, exact=True)

        expect(page.get_by_role("heading", name="The Colours of Home")).to_be_visible()
        expect(page).to_have_url(BASE + "/")
        expect(page.locator(".cz-message")).to_have_count(4)
        expect(page.locator("video")).to_have_count(1)
        expect(page.locator(".cz-message").last).to_be_in_viewport()
        expect(page.locator(".cz-message").first).not_to_contain_text("PK")
        page.screenshot(path=output / "history.png")
        button("Show earlier messages (8)").click()
        expect(page.locator(".cz-message")).to_have_count(12)
        expect(
            page.get_by_text("This earlier file couldn’t be read as text.")
        ).to_be_visible()
        button("Read saved script").click()
        expect(page.get_by_role("dialog")).to_contain_text(TITLE)
        page.keyboard.press("Escape")
        button("Read more").click()
        button("Show less").click()
        button("Latest messages").click()
        expect(page.locator(".cz-message").last).to_be_in_viewport()
        button("Veo 3.1").click()
        expect(page.locator("video")).to_have_attribute(
            "src", "/api/productions/first/files/veo.mp4"
        )
        button("Versions (2)").click()
        page.get_by_role("button", name="Lip sync test").click()
        expect(page.locator("video")).to_have_count(1)
        expect(page.locator("video")).to_have_attribute(
            "src", "/api/productions/old/files/lip-test.mp4"
        )
        expect(page.get_by_text("Approve preview & make episode")).to_have_count(0)
        draft = page.get_by_label("Message the producer")
        draft.fill("Keep this draft.")
        draft.press("Shift+Enter")
        expect(draft).to_have_value("Keep this draft.\n")
        button("Open navigation").click()
        button("A second story").click()
        expect(draft).to_have_value("")
        button("Open navigation").click()
        button("The Colours of Home").click()
        expect(draft).to_have_value("Keep this draft.\n")
        for width in (1024, 880, 768, 390, 320):
            page.set_viewport_size({"width": width, "height": 820})
            if width <= 860:
                button("Chat").click()
                expect(draft).to_be_visible()
                expect(page.locator(".cz-message").last).to_be_in_viewport()
                if width == 390:
                    page.screenshot(path=output / "history-mobile.png")
                button("Videos").click()
                expect(page.locator("video")).to_be_visible()
            for selector in (
                ".cz-work",
                ".cz-top",
                ".cz-video-actions",
                ".cz-review-scroll",
                ".cz-composer",
                ".cz-scroll",
            ):
                assert page.locator(selector).evaluate(
                    "(el)=>el.scrollWidth<=el.clientWidth+1"
                ), (width, selector)
        PROJECT["runs"].insert(
            0,
            dict(
                RUN,
                id="failed",
                comparison=0,
                outputs=[],
                state="sync_rejected",
                error="Sync 3 couldn’t read the picture or recording.",
            ),
        )
        page.reload()
        button("Videos").click()
        retry = button("Retry lip sync")
        expect(retry).to_be_visible()
        expect(page.locator(".cz-progress")).to_contain_text("uses provider credits")
        expect(page.locator(".cz-progress")).to_contain_text("stop for your approval")
        expect(button("Resume production")).to_have_count(0)
        expect(button("Approve preview & make episode")).to_have_count(0)
        assert not retries
        page.screenshot(path=output / "retry-mobile.png")
        page.set_viewport_size({"width": 1280, "height": 820})
        expect(retry).to_be_visible()
        page.screenshot(path=output / "retry-desktop.png")
        retry.click()
        expect(button("Pause production")).to_be_visible()
        assert len(retries) == 1
        assert not failures, failures
        browser.close()
    print(
        "PASS: long history, script reader, earlier files, video versions, navigation, retained drafts and phone layouts."
    )


if __name__ == "__main__":
    main()
