import json
import locale
import os
import sys
import time
from datetime import datetime as dt
from pathlib import Path

from cloakbrowser import launch
from dotenv import load_dotenv

locale.setlocale(locale.LC_TIME, "ro_RO.UTF-8")

load_dotenv()

license_key = os.getenv("CLOAK_LICENSE_KEY")
if not license_key:
    raise ValueError("Missing CLOAK_LICENSE_KEY in .env file")

airports = ["henri-coanda", "baneasa"]


def goto_with_retry(page, url: str, retries: int = 3):
    for attempt in range(1, retries + 1):
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=60000)
            return
        except Exception as e:
            print(f"[WARN] Attempt {attempt}/{retries} failed for {url}: {e}")
            if attempt == retries:
                raise
            time.sleep(5)


proxy_url = os.getenv("PROXY_URL")
browser = launch(
    license_key=license_key,
    headless=False,
    humanize=True,
    human_preset="careful",
    geoip=False,
    proxy=proxy_url if proxy_url else None,
)

try:
    page = browser.new_page()
    # 1. Confirm proxy is loaded and check the actual exit IP the browser uses
    print(f"PROXY_URL loaded: {'yes' if proxy_url else 'NO (empty!)'}")
    goto_with_retry(page, "https://api.ipify.org?format=json")
    print(f"Browser exit IP: {page.evaluate('() => document.body.innerText').strip()}")
    # Warm up on the homepage so Cloudflare clears and sets cf_clearance
    print("Warming up on bucharestairports.ro...")
    goto_with_retry(page, "https://bucharestairports.ro/")

    cleared = False
    for i in range(45):
        title = page.title()
        body_text = page.evaluate("() => document.body ? document.body.innerText : ''")
        if (
            "Performing security verification" not in body_text
            and "Just a moment" not in title
            and "Cloudflare" not in title
        ):
            cleared = True
            print(f"Cloudflare cleared after {i}s — title: {title!r}")
            break
        time.sleep(1)

    if not cleared:
        page.screenshot(path="cf_debug.png", full_page=True)
        print(f"[WARN] Cloudflare still showing after 45s — title: {page.title()!r}")

    any_saved = False
    for airport in airports:
        url = f"https://bucharestairports.ro/wp-json/fds/v1/flights?airport={airport}&language=ro"
        print(f"Fetching {airport}...")

        raw_text = page.evaluate(
            """
            async (targetUrl) => {
                const r = await fetch(targetUrl, { credentials: "include" });
                return await r.text();
            }
            """,
            url,
        )

        try:
            data = json.loads(raw_text)
            now = dt.now()
            today_date = now.date()
            suffix = "noapte" if now.hour < 6 else "zi"
            filename = f"flights_{airport}_{today_date}_{suffix}.json"

            out_dir = Path(__file__).resolve().parent / str(today_date)
            out_dir.mkdir(parents=True, exist_ok=True)
            out_path = out_dir / filename
            out_path.write_text(
                json.dumps(data, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            print(f"Saved {airport}: {len(data)} flights -> {out_path}")
            any_saved = True
        except json.JSONDecodeError:
            print(
                f"Failed {airport} (not JSON). Title: {page.title()!r}. "
                f"Snippet:\n{raw_text[:300]}"
            )

    if not any_saved:
        sys.exit(1)
finally:
    browser.close()
