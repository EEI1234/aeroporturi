import json
import os
import time
from pathlib import Path
from datetime import datetime as dt
import locale
from cloakbrowser import launch
from dotenv import load_dotenv

locale.setlocale(locale.LC_TIME, 'ro_RO.UTF-8')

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

    # Warm up on the homepage so Cloudflare clears and sets cf_clearance
    page.goto(
        "https://bucharestairports.ro/",
        wait_until="domcontentloaded",
        timeout=60000,
    )
    time.sleep(8)
    #print(f"Homepage title: {page.title()}")

    for airport in airports:
        url = f"https://bucharestairports.ro/wp-json/fds/v1/flights?airport={airport}&language=ro"
        print(f"Fetching {airport}...")
        goto_with_retry(page, url)
        # Wait up to 15s for the body to contain valid JSON
        saved = False
        raw_text = ""
        for _ in range(15):
            raw_text = page.evaluate("() => document.body.innerText")
            try:
                data = json.loads(raw_text)
                today_date = dt.now().date()
                if dt.now().hour < 6:
                    filename = f"flights_{airport}_{today_date}_noapte.json"
                else:
                    filename = f"flights_{airport}_{today_date}_zi.json"
                script_dir = os.path.dirname(os.path.abspath(__file__))
                script_sub_dir = Path(os.path.join(script_dir,f'{today_date}'))
                script_sub_dir.mkdir(parents=True,exist_ok=True)
                out_path = os.path.join(script_sub_dir, filename)
                with open(out_path, "w", encoding="utf-8") as f:
                    json.dump(data, f, ensure_ascii=False, indent=2)
                print(f"Saved {airport}: {len(data)} flights -> {out_path}")
                saved = True
                break
            except json.JSONDecodeError:
                time.sleep(1)

        if not saved:
            print(f"Failed {airport} (not JSON yet). Snippet:\n{raw_text[:300]}")
finally:
    browser.close()
