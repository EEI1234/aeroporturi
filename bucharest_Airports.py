import html
import json
import os
import re
import sys
from datetime import datetime as dt
from pathlib import Path
from urllib.parse import urlparse

import requests
from dotenv import load_dotenv

load_dotenv()

BYPARR_URL = os.getenv("BYPARR_URL", "http://127.0.0.1:8191/v1")
PROXY_URL = os.getenv("PROXY_URL")
airports = ["henri-coanda", "baneasa"]


def build_proxy_headers(proxy_url: str | None) -> dict[str, str]:
    if not proxy_url:
        return {}
    parsed = urlparse(proxy_url)
    server = f"{parsed.scheme}://{parsed.hostname}:{parsed.port}"
    headers = {"X-Proxy-Server": server}
    if parsed.username:
        headers["X-Proxy-Username"] = parsed.username
    if parsed.password:
        headers["X-Proxy-Password"] = parsed.password
    return headers


def extract_json_text(response_html: str) -> str:
    # Browsers often wrap raw JSON responses in <pre>...</pre>
    m = re.search(r"<pre[^>]*>(.*?)</pre>", response_html, re.DOTALL | re.IGNORECASE)
    if m:
        return html.unescape(m.group(1)).strip()
    return response_html.strip()


def wait_for_byparr(base_url: str, timeout_s: int = 60):
    health_url = base_url.rsplit("/v1", 1)[0] + "/health"
    for _ in range(timeout_s):
        try:
            if requests.get(health_url, timeout=5).status_code == 200:
                print("Byparr is ready.")
                return
        except requests.RequestException:
            pass
    print("[WARN] Byparr /health check did not respond in time; continuing anyway.")


wait_for_byparr(BYPARR_URL)
headers = {"Content-Type": "application/json", **build_proxy_headers(PROXY_URL)}

now = dt.now()
today_date = now.date()
suffix = "noapte" if now.hour < 6 else "zi"
out_dir = Path(__file__).resolve().parent / str(today_date)
out_dir.mkdir(parents=True, exist_ok=True)

any_saved = False
for airport in airports:
    target_url = f"https://bucharestairports.ro/wp-json/fds/v1/flights?airport={airport}&language=ro"
    print(f"Fetching {airport} via Byparr (proxy={'yes' if PROXY_URL else 'NO'})...")

    try:
        resp = requests.post(
            BYPARR_URL,
            headers=headers,
            json={
                "cmd": "request.get",
                "url": target_url,
                "maxTimeout": 90000,
            },
            timeout=120,
        )
        resp.raise_for_status()
        payload = resp.json()
    except Exception as e:
        print(f"Failed {airport} (Byparr request error): {e}")
        continue

    raw_html = payload.get("solution", {}).get("response", "")
    raw_text = extract_json_text(raw_html)

    try:
        data = json.loads(raw_text)
        if airport == 'henri-coanda':
            out_path = out_dir / f"flights_OTP_{today_date}_{suffix}.json"
        elif airport == 'baneasa':
            out_path = out_dir / f"flights_BBU_{today_date}_{suffix}.json"
        out_path.write_text(
            json.dumps(data, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"Saved {airport}: {len(data)} flights -> {out_path}")
        any_saved = True
    except json.JSONDecodeError:
        print(f"Failed {airport} (not JSON). Snippet:\n{raw_text[:300]}")

if not any_saved:
    sys.exit(1)
