"""Record docs/demo.gif from the deployed page, with docs/walkthrough.md's cast: the manager gets a
cited summary of e038 and opens a source; a peer asks for the same summary and is refused.
(The page's suggestions are a native datalist, which screenshots do not capture.)

    uv run --no-project --with playwright --with pillow python scripts/record_demo.py \
      "$(TF_WORKSPACE=aws terraform -chdir=infra output -raw web_url)"

Needs `make deploy` (the page, and seeded users in .cognito-users-aws) and a Playwright
Chromium (`playwright install chromium`, or CHROMIUM=<path to an executable>). Prints step
names only: never passwords, tokens or summary text.
"""

import io
import os
import sys
from pathlib import Path

from PIL import Image
from playwright.sync_api import Page, sync_playwright

USERS = Path(".cognito-users-aws")
OUT = Path("docs/demo.gif")
SUBJECT = "e038"
MANAGER, PEER = "e033", "e034"
VIEWPORT = {"width": 1200, "height": 720}
WIDTH = 960  # the GIF's width; frames are scaled down to it

web = sys.argv[1].rstrip("/")
passwords = dict(line.split("=", 1) for line in USERS.read_text().splitlines() if "=" in line)
frames: list[tuple[Image.Image, int]] = []  # (frame, milliseconds on screen)


def shot(page: Page, step: str, ms: int) -> None:
    print(step)
    image = Image.open(io.BytesIO(page.screenshot())).convert("RGB")
    frames.append((image.resize((WIDTH, round(image.height * WIDTH / image.width))), ms))


def sign_in(page: Page, username: str) -> None:
    page.goto(web)
    shot(page, f"{username}: signed out", 1200)
    page.get_by_role("button", name="Sign in").click()
    page.wait_for_url("**amazoncognito.com/**")
    page.locator("input[name=username]").fill(username)
    password = page.locator("input[name=password]")
    if not password.is_visible():  # username first, then password
        page.locator("button[type=submit]").first.click()
    password.fill(passwords[username])
    shot(page, f"{username}: managed login", 1500)
    page.locator("button[type=submit]").first.click()
    page.wait_for_url(f"{web}/", timeout=30_000)


def ask(page: Page) -> None:
    page.get_by_label("Employee ID").fill(SUBJECT)
    page.get_by_role("button", name="Summarize").click()
    shot(page, "summarizing", 1200)
    page.wait_for_selector(".draft, [role=alert]", timeout=45_000)


with sync_playwright() as p:
    chromium = os.environ.get("CHROMIUM")
    browser = p.chromium.launch(executable_path=chromium) if chromium else p.chromium.launch()

    page = browser.new_page(viewport=VIEWPORT)
    sign_in(page, MANAGER)
    ask(page)
    shot(page, "manager: cited summary", 3500)
    page.locator("button.cite").first.click()
    page.locator("section.source p").first.wait_for(timeout=20_000)
    shot(page, "manager: a citation opens its source", 4000)
    page.close()

    page = browser.new_page(viewport=VIEWPORT)
    sign_in(page, PEER)
    ask(page)
    shot(page, "peer: refused", 4000)
    page.close()
    browser.close()

first, *rest = frames
first[0].save(
    OUT,
    save_all=True,
    append_images=[f for f, _ in rest],
    duration=[ms for _, ms in frames],
    loop=0,
    optimize=True,
)
print(f"{OUT}: {len(frames)} frames, {OUT.stat().st_size // 1024} KB")
