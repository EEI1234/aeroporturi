from datetime import datetime as dt, time as dtime, timedelta
from pathlib import Path
import json
import locale
import os
import re
from zoneinfo import ZoneInfo
import requests
from bs4 import BeautifulSoup
import csv 

try:
    locale.setlocale(locale.LC_TIME, "ro_RO.UTF-8")
except locale.Error:
    pass

RO_TZ = ZoneInfo("Europe/Bucharest")

# zboruri de tip JSON
HEADERS = {
    "Accept": "application/json",
    "Accept-Encoding": "gzip, deflate, br, zstd",
    "Accept-Language": "en-GB,en;q=0.9",
    "Connection": "keep-alive",
    "DNT": "1",
    "Referer": "https://www.airportcluj.ro/plecari/",
    "Sec-Fetch-Dest": "empty",
    "Sec-Fetch-Mode": "cors",
    "Sec-Fetch-Site": "same-origin",
    "Sec-GPC": "1",
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:162.0) "
        "Gecko/20100101 Firefox/162.0"
    ),
}

def _extract_items(data) -> list[dict]:
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        return data.get("flights") or data.get("data") or []
    return []


def filter_06_to_06(flights: list[dict], today_date, key: str = "scheduled") -> list[dict]:
    """Keep only flights whose scheduled timestamp (in Europe/Bucharest) is in [today 06:00, tomorrow 06:00)."""
    start_dt = dt.combine(today_date, dtime(6, 0), tzinfo=RO_TZ)
    end_dt = start_dt + timedelta(days=1)

    filtered = []
    for item in flights:
        raw = item.get(key)
        if not raw or not isinstance(raw, str):
            continue
        try:
            parsed_dt = dt.fromisoformat(raw.replace("Z", "+00:00"))
            local_dt = parsed_dt.astimezone(RO_TZ)
            if start_dt <= local_dt < end_dt:
                filtered.append(item)
        except ValueError:
            continue

    return filtered

# CLJ
def parse_clj() -> list[dict]:
    airport = "cluj"
    flight_types = ["arrival", "departure"]

    now_ro = dt.now(RO_TZ)
    base_date = now_ro.date() if now_ro.hour >= 6 else (now_ro.date() - timedelta(days=1))
    next_date = base_date + timedelta(days=1)

    urls = [
        f"https://www.airportcluj.ro/wp-json/airport{airport}-flights/v1/flights"
        f"?type={ft}&date={d}&limit=500"
        for ft in flight_types
        for d in (base_date, next_date)
    ]

    flights: list[dict] = []

    # 1. Try curl_cffi first
    try:
        from curl_cffi import requests as cffi_requests

        with cffi_requests.Session(impersonate="firefox") as s:
            warm = s.get(
                "https://www.airportcluj.ro/plecari/",
                headers={
                    "User-Agent": HEADERS["User-Agent"],
                    "Accept-Language": HEADERS["Accept-Language"],
                },
                timeout=25,
            )
            print(f"[DEBUG] Warm-up status: {warm.status_code}")

            for url in urls:
                r = s.get(url, headers=HEADERS, timeout=25)
                print(f"[DEBUG] {url} -> HTTP {r.status_code}")
                r.raise_for_status()
                items = _extract_items(r.json())
                print(f"[DEBUG]   extracted {len(items)} items")
                flights.extend(items)
    except Exception as e:
        print(f"[WARN] curl_cffi failed for CLJ ({e}); falling back to standard requests.")
        flights.clear()

    # 2. Fallback to standard requests
    if not flights:
        with requests.Session() as s:
            s.headers.update(HEADERS)
            for url in urls:
                try:
                    r = s.get(url, timeout=25)
                    print(f"[DEBUG] Fallback {url} -> HTTP {r.status_code}")
                    r.raise_for_status()
                    items = _extract_items(r.json())
                    print(f"[DEBUG]   extracted {len(items)} items")
                    flights.extend(items)
                except Exception as e:
                    print(f"[FAIL] {url} -> {e}")

    print(f"[DEBUG] Total raw flights before filter: {len(flights)}")

    # 3. Filter to [base_date 06:00, next_date 06:00) and save
    if flights:
        flights = filter_06_to_06(flights, base_date)
        print(f"[DEBUG] Total flights after 06:00-06:00 filter: {len(flights)}")
        script_dir = os.path.dirname(os.path.abspath(__file__))
        script_sub_dir = Path(os.path.join(script_dir,f'{dt.now().date()}'))
        script_sub_dir.mkdir(parents=True,exist_ok=True)
        if dt.now().hour < 6:
            out_path = os.path.join(script_sub_dir, f"flights_{airport}_noapte.json")
        else:
            out_path = os.path.join(script_sub_dir, f"flights_{airport}_zi.json")
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(flights, f, ensure_ascii=False, indent=2)
        print(f"Saved {airport}: {len(flights)} flights -> {out_path}")
    else:
        print(f"Failed {airport}: no flights retrieved")

    return flights

# BCM
ZBOR24_HEADERS = {
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-GB,en;q=0.9",
    "DNT": "1",
    "Origin": "https://www.bacauairport.ro",
    "Referer": "https://www.bacauairport.ro/",
    "Sec-Fetch-Dest": "empty",
    "Sec-Fetch-Mode": "cors",
    "Sec-Fetch-Site": "cross-site",
    "Sec-GPC": "1",
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:162.0) "
        "Gecko/20100101 Firefox/162.0"
    ),
}

def parse_bcm() -> list[dict]:
    flight_types = ["arrivals", "departures"]
    now_ro = dt.now(RO_TZ)
    base_date = now_ro.date() if now_ro.hour >= 6 else (now_ro.date() - timedelta(days=1))
    
    flights: list[dict] = []
    for direction in flight_types:
        url = f'https://www.zbor24.ro/api/flight/v2/flight-status/BCM/{direction}?lang=ro'
        response = requests.get(url,headers=ZBOR24_HEADERS, timeout=25)
        response.raise_for_status()
        data = response.json()
        #print(f"[DEBUG] {direction} keys: {list(data.keys()) if isinstance(data, dict) else type(data)}")
        items = data.get("data",{}).get("flights") or []
        #print(f"[DEBUG] {direction} items count: {len(items)}")
        
        for item in items:
            item['direction'] = direction 
        flights.extend(items)
        
    if flights:
        flights = filter_06_to_06(flights, base_date,key="scheduledAt")
        print(f"[DEBUG] Total flights after 06:00-06:00 filter: {len(flights)}")
        script_dir = os.path.dirname(os.path.abspath(__file__))
        script_sub_dir = Path(os.path.join(script_dir,f'{now_ro.date()}'))
        script_sub_dir.mkdir(parents=True,exist_ok=True)
        out_path = os.path.join(script_sub_dir, f"flights_BCM.json")
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(flights, f, ensure_ascii=False, indent=2)
        print(f"Saved BCM: {len(flights)} flights -> {out_path}")
    else:
        print(f"Failed BCM: no flights retrieved")
    return flights

# CRA
def parse_fids_flightradar(iata: str, origin: str) -> list[dict]:
    """Trage JSON direct din widgetul fids.flightradar.live."""
    headers = {
        "Accept": "*/*",
        "Accept-Language": "en-GB,en;q=0.9",
        "Origin": origin,
        "Sec-Fetch-Dest": "empty",
        "Sec-Fetch-Mode": "cors",
        "Sec-Fetch-Site": "cross-site",
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:162.0) "
            "Gecko/20100101 Firefox/162.0"
        ),
    }
    flights = []
    proxy_url = os.getenv("PROXY_URL", "").strip() or None
    proxies = {"http": proxy_url, "https": proxy_url} if proxy_url else None
    for direction in ['arrivals', 'departures']:
        url = f"https://fids.flightradar.live/api/schedules/{direction}/{iata.upper()}"
        r = requests.get(url, headers=headers, proxies=proxies, timeout=25)
        r.raise_for_status()
        data = r.json()
        items = data if isinstance(data, list) else (data.get("data") or data.get("flights") or [])
        flights.extend(items)
    return flights

def parse_cra()->list[dict]:
    flights = parse_fids_flightradar("CRA", "https://aeroportcraiova.ro")
    if flights:
        script_dir = os.path.dirname(os.path.abspath(__file__))
        script_sub_dir = Path(os.path.join(script_dir,f'{dt.now().date()}'))
        script_sub_dir.mkdir(parents=True,exist_ok=True)
        out_path = os.path.join(script_sub_dir, f"flights_craiova.json")
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(flights, f, ensure_ascii=False, indent=2)
        print(f"Saved craiova: {len(flights)} flights -> {out_path}")
    else:
        print(f"Failed craiova: no flights retrieved")
    return flights


# zboruri de tip html
# BAY
def parse_bay():
    data = []
    for direction in ['sosiri','plecari']:
        url = f"https://aimm.eu/pasageri/program-{direction}/"
        response = requests.get(url)
        response.raise_for_status()
        soup = BeautifulSoup(response.content, 'html.parser')
        items = soup.select("div.ewf-schedule__flights ul.list li")
        for li in items:
            def get_text(cls: str)-> str:
                elem = li.find("span", class_=cls)
                return elem.get_text(strip=True) if elem else ""
            
            today_str = dt.now().strftime("%d.%m.%Y")
            tomorrow_str = (dt.now() + timedelta(days=1)).strftime("%d.%m.%Y")

            flight_date = get_text("ewf-flight-date")
            flight_time = get_text("ewf-flight-time")
            
            if flight_date == today_str:
                data.append({
                    "direction": "arrival" if direction == "sosiri" else "departure",
                    "date": get_text("ewf-flight-date"),
                    "time": get_text("ewf-flight-time"),
                    "flight": get_text("ewf-flight-number"),
                    "airline": get_text("ewf-flight-airline"),
                    "location": get_text("ewf-flight-location"),
                    "details": get_text("ewf-flight-details"),
                })
            elif flight_date == tomorrow_str:
                if flight_time < "06:00":
                    data.append({
                                        "direction": "arrival" if direction == "sosiri" else "departure",
                                        "date": get_text("ewf-flight-date"),
                                        "time": get_text("ewf-flight-time"),
                                        "flight": get_text("ewf-flight-number"),
                                        "airline": get_text("ewf-flight-airline"),
                                        "location": get_text("ewf-flight-location"),
                                        "details": get_text("ewf-flight-details"),
                                    })
    if data:
        script_dir = os.path.dirname(os.path.abspath(__file__))
        script_sub_dir = Path(os.path.join(script_dir,f'{dt.now().date()}'))
        script_sub_dir.mkdir(parents=True,exist_ok=True)
        out_path = os.path.join(script_sub_dir, "flights_bay.json")
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        print(f"Saved BAY: {len(data)} flights -> {out_path}")
    else:
        print("Failed BAY: no flights found")
    return data

# SUJ
def parse_suj():
    now_ro = dt.now(RO_TZ)
    base_date = now_ro.date() if now_ro.hour >= 6 else (now_ro.date() - timedelta(days=1))

    url = "https://www.aeroportulsatumare.ro/sosiri-si-plecari.html"
    response = requests.get(url, timeout=25)
    response.raise_for_status()

    soup = BeautifulSoup(response.content, "html.parser")
    rows = soup.select("section.flights table tbody tr")

    flights: list[dict] = []
    for tr in rows:
        cols = tr.find_all("td")
        if len(cols) < 5:
            continue

        time_tag = cols[0].find("time")
        raw_date = time_tag.get("datetime", "") if time_tag else ""
        date_iso = str(raw_date).strip()
        time_str = cols[1].get_text(strip=True)
        direction_raw = cols[2].get_text(strip=True).lower()
        city = cols[3].get_text(strip=True)
        airline = cols[4].get_text(strip=True)

        scheduled_at = ""
        if date_iso and time_str:
            hour, minute = map(int, time_str.split(":"))
            local_dt = dt.fromisoformat(date_iso).replace(
                hour=hour, minute=minute, tzinfo=RO_TZ
            )
            scheduled_at = local_dt.isoformat()

        flights.append({
            "flight": "W93650" if "Sosire" in direction_raw else "W93649",
            "direction": "arrivals" if "Sosire" in direction_raw else "departures",
            "date": date_iso,
            "time": time_str,
            "scheduledAt": scheduled_at,
            "city": city,
            "airline": airline,
        })

    if flights:
        flights = filter_06_to_06(flights, base_date, key="scheduledAt")
        print(f"[DEBUG] Total SUJ flights after 06:00-06:00 filter: {len(flights)}")
        script_dir = os.path.dirname(os.path.abspath(__file__))
        script_sub_dir = Path(os.path.join(script_dir, f"{now_ro.date()}"))
        script_sub_dir.mkdir(parents=True, exist_ok=True)
        out_path = os.path.join(script_sub_dir, "flights_SUJ.json")
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(flights, f, ensure_ascii=False, indent=2)
        print(f"Saved SUJ: {len(flights)} flights -> {out_path}")
    else:
        print("Failed SUJ: no flights retrieved")

    return flights
        
if __name__ == "__main__":
    parse_clj()
    parse_cra()
    parse_bay()
    parse_bcm()
    parse_suj()
