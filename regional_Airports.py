from datetime import datetime as dt, time as dtime, timedelta
from pathlib import Path
import json
import locale
import os
from zoneinfo import ZoneInfo
import requests
from bs4 import BeautifulSoup
import csv
import io

try:
    locale.setlocale(locale.LC_TIME, "ro_RO.UTF-8")
except locale.Error:
    pass

RO_TZ = ZoneInfo("Europe/Bucharest")
now_ro = dt.now(RO_TZ)

def is_hour_minute(value):
    try:
        dt.strptime(value, "%H:%M")
        return True
    except ValueError:
        return False


def write_JSON(data: list[dict], iata: str, suffix: str = "") -> str:
    script_dir = os.path.dirname(os.path.abspath(__file__))
    script_sub_dir = Path(os.path.join(script_dir, f"{now_ro.date()}"))
    script_sub_dir.mkdir(parents=True, exist_ok=True)
    out_path = os.path.join(
        script_sub_dir,
        f"flights_{iata.upper()}{'_' + suffix if suffix else ''}.json",
    )
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    return out_path


# zboruri de tip JSON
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
    airport = "cluj"
    flight_types = ["arrival", "departure"]

    base_date = (
        now_ro.date() if now_ro.hour >= 6 else (now_ro.date() - timedelta(days=1))
    )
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
        print(
            f"[WARN] curl_cffi failed for CLJ ({e}); falling back to standard requests."
        )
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
        out_path = (
            write_JSON(flights, "clj", "noapte")
            if now_ro.hour < 6
            else write_JSON(flights, "clj", "zi")
        )
        print(f"Saved {airport}: {len(flights)} flights -> {out_path}")
    else:
        print(f"Failed {airport}: no flights retrieved")

    return flights

# BCM
def parse_bcm() -> list[dict]:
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
    flight_types = ["arrivals", "departures"]
    base_date = (
        now_ro.date() if now_ro.hour >= 6 else (now_ro.date() - timedelta(days=1))
    )

    flights: list[dict] = []
    for direction in flight_types:
        url = (
            f"https://www.zbor24.ro/api/flight/v2/flight-status/BCM/{direction}?lang=ro"
        )
        response = requests.get(url, headers=ZBOR24_HEADERS, timeout=25)
        response.raise_for_status()
        data = response.json()
        items = data.get("data", {}).get("flights") or []

        for item in items:
            item["direction"] = direction
        flights.extend(items)

    if flights:
        flights = filter_06_to_06(flights, base_date, key="scheduledAt")
        print(f"[DEBUG] Total flights after 06:00-06:00 filter: {len(flights)}")
        out_path = write_JSON(flights, "bcm")
        print(f"Saved BCM: {len(flights)} flights -> {out_path}")
    else:
        print("Failed BCM: no flights retrieved")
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
    for direction in ["arrivals", "departures"]:
        url = f"https://fids.flightradar.live/api/schedules/{direction}/{iata.upper()}"
        r = requests.get(url, headers=headers, proxies=proxies, timeout=25)
        r.raise_for_status()
        data = r.json()
        items = (
            data
            if isinstance(data, list)
            else (data.get("data") or data.get("flights") or [])
        )
        flights.extend(items)
    return flights


def save_and_merge_cra(new_flights: list[dict], output_path: Path):
    existing = {}
    if output_path.exists():
        try:
            for f in json.loads(output_path.read_text(encoding="utf-8")):
                key = (
                    f.get("flight_iata"),
                    f.get("dep_time_ts") or f.get("arr_time_ts"),
                )
                existing[key] = f
        except (json.JSONDecodeError, OSError):
            pass

    for f in new_flights:
        key = (f.get("flight_iata"), f.get("dep_time_ts") or f.get("arr_time_ts"))
        existing[key] = f  # updates existing flight status with the freshest data

    merged = sorted(
        existing.values(),
        key=lambda x: x.get("dep_time_ts") or x.get("arr_time_ts") or 0,
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(merged, indent=2, ensure_ascii=False), encoding="utf-8"
    )


def parse_cra() -> list[dict]:
    flights = parse_fids_flightradar("CRA", "https://aeroportcraiova.ro")
    if flights:
        script_dir = Path(__file__).resolve().parent
        script_sub_dir = script_dir / str(now_ro.date())
        out_path = script_sub_dir / "flights_CRA.json"
        save_and_merge_cra(flights, out_path)
        print(f"Saved craiova: {len(flights)} fetched (merged) -> {out_path}")
    else:
        print("Failed craiova: no flights retrieved")
    return flights

#IAS
def parse_ias() -> list[dict]:
    headers = {
            "Accept": "*/*",
            "Accept-Language": "en-GB,en;q=0.9",
            "Connection": "keep-alive",
            "DNT": "1",
            "Origin": "https://aeroport-iasi.ro",
            "Referer": "https://aeroport-iasi.ro/",
            "Sec-Fetch-Dest": "empty",
            "Sec-Fetch-Mode": "cors",
            "Sec-Fetch-Site": "cross-site",
            "Sec-GPC": "1",
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:162.0) "
                "Gecko/20100101 Firefox/162.0"
            ),
        }
    base_date = (
            now_ro.date() if now_ro.hour >= 6 else (now_ro.date() - timedelta(days=1))
        )
    
    flights: list[dict] = []
    url = (
        f"https://data.aeroport.dev/v1/flights.json"
    )
    response = requests.get(url, headers=headers, timeout=25)
    response.raise_for_status()
    data = response.json()
    items = data.get("flights") or []
    flights.extend(items)
    
    if flights:
        flights = filter_06_to_06(flights, base_date, key="scheduledAt")
        print(f"[DEBUG] Total flights after 06:00-06:00 filter: {len(flights)}")
        out_path = write_JSON(flights, "ias")
        print(f"Saved IAS: {len(flights)} flights -> {out_path}")
    else:
        print("Failed IAS: no flights retrieved")
    return flights

# zboruri de tip CSV

# OMR
def parse_omr() -> list[dict]:
    base_date = (
        now_ro.date() if now_ro.hour >= 6 else (now_ro.date() - timedelta(days=1))
    )
    next_date = base_date + timedelta(days=1)

    base_str = base_date.strftime("%d.%m.%Y")
    next_str = next_date.strftime("%d.%m.%Y")

    urls = {
        "departures": "https://aeroportoradea.ro/data/plecari.csv",
        "arrivals": "https://aeroportoradea.ro/data/sosiri.csv",
    }

    flights: list[dict] = []

    for direction, url in urls.items():
        response = requests.get(url, timeout=25)
        response.raise_for_status()

        reader = csv.reader(io.StringIO(response.content.decode("utf-8-sig")))
        for row in reader:
            if len(row) < 5:
                continue

            date_raw = row[0].strip()
            logo_path = row[1].strip()
            flight_code = row[2].strip()
            city = row[3].strip()
            time_str = row[4].strip()

            if not date_raw or not time_str or ":" not in time_str:
                continue

            # Păstrăm doar fereastra locală [base_date 06:00, next_date 06:00)
            in_window = (
                (date_raw == base_str and time_str >= "06:00")
                or (date_raw == next_str and time_str < "06:00")
            )
            if not in_window:
                continue

            airline = (
                logo_path.rsplit("/", 1)[-1]
                .split("-")[0]
                .split(".")[0]
                .capitalize()
            )

            flights.append(
                {
                    "flight": flight_code,
                    "direction": direction,
                    "date": date_raw,
                    "time": time_str,
                    "city": city,
                    "airline": airline,
                }
            )

    if flights:
        out_path = write_JSON(flights, "omr")
        print(f"Saved OMR: {len(flights)} flights -> {out_path}")
    else:
        print("Failed OMR: no flights retrieved")

    return flights

# Zboruri de tip html

# GHV
def get_flights(today_rows_arrivals, upcoming_rows_arrivals, today_rows_departures, upcoming_rows_departures) -> list[dict]:
    data_all = []
    today_str = now_ro.date()
    sections = [
        (today_rows_arrivals, "arrivals"),
        (upcoming_rows_arrivals, "arrivals"),
        (today_rows_departures, "departures"),
        (upcoming_rows_departures, "departures"),
    ]
    for section, direction in sections:
        for tr in section:
            cols = tr.find_all("td")
            if len(cols) < 4:
                continue

            # 1. Time & ISO datetime (parsed with Romania timezone)
            time_tag = cols[0].find("time")
            scheduled_at = time_tag.get("datetime", "") if time_tag else ""
            if not scheduled_at:
                continue

            flight_dt = dt.fromisoformat(scheduled_at).astimezone(RO_TZ)
            flight_date = flight_dt.date()
            time_str = flight_dt.strftime("%H:%M")  # mereu ora locală RO

            # 2. Flight number
            flight_no = cols[1].get_text(strip=True)

            # 3. City & Airport code (two separate <span> tags)
            spans = cols[2].find_all("span")
            city = spans[0].get_text(strip=True) if len(spans) > 0 else ""
            iata = spans[1].get_text(strip=True).strip("()") if len(spans) > 1 else ""

            # 4. Airline (from <span> or <img> alt if the span is hidden/empty)
            airline_span = cols[3].find("span")
            airline = airline_span.get_text(strip=True) if airline_span else ""
            if not airline:
                img = cols[3].find("img")
                airline = str(img.get("alt", "")).strip() if img else ""

            # 5. Details
            details_span = cols[4].find("span") if len(cols) > 4 else None
            details = details_span.get_text(strip=True) if details_span else ""

            if today_str < flight_date and time_str >= "06:00":
                continue

            data_all.append(
                {
                    "flight": flight_no,
                    "airline": airline,
                    "time": time_str,
                    "date": scheduled_at,
                    "direction": direction,
                    "location": "_".join((city, iata)),
                    "details": details,
                }
            )
    return data_all

def parse_ghv():
    url = "https://brasovaeroport.ro/en/"
    response = requests.get(url)
    response.raise_for_status()
    soup = BeautifulSoup(response.content, "html.parser")

    # Arrivals today + tomorrow
    today_rows_arrivals = soup.select('tbody[data-flight-tbody="arrivals-today"] tr')
    upcoming_rows_arrivals = soup.select(
        'tbody[data-flight-tbody="arrivals-upcoming"] tr'
    )

    # Departures today + tomorrow
    today_rows_departures = soup.select(
        'tbody[data-flight-tbody="departures-today"] tr'
    )
    upcoming_rows_departures = soup.select(
        'tbody[data-flight-tbody="departures-upcoming"] tr'
    )

    data = get_flights(
        today_rows_arrivals,
        upcoming_rows_arrivals,
        today_rows_departures,
        upcoming_rows_departures,
    )

    if data:
        out_path = write_JSON(data, "ghv")
        print(f"Saved GHV: {len(data)} flights -> {out_path}")
    else:
        print("Failed GHV: no flights found")
    return data

# BAY
def parse_bay():
    data = []
    today_str = now_ro.strftime("%d.%m.%Y")
    tomorrow_str = (now_ro + timedelta(days=1)).strftime("%d.%m.%Y")

    for direction in ["sosiri", "plecari"]:
        url = f"https://aimm.eu/pasageri/program-{direction}/"
        response = requests.get(url)
        response.raise_for_status()
        soup = BeautifulSoup(response.content, "html.parser")
        items = soup.select("div.ewf-schedule__flights ul.list li")
        for li in items:

            def get_text(cls: str) -> str:
                elem = li.find("span", class_=cls)
                return elem.get_text(strip=True) if elem else ""

            flight_date = get_text("ewf-flight-date")
            flight_time = get_text("ewf-flight-time")

            if flight_date == today_str or (
                flight_date == tomorrow_str and flight_time < "06:00"
            ):
                data.append(
                    {
                        "direction": "arrival" if direction == "sosiri" else "departure",
                        "date": flight_date,
                        "time": flight_time,
                        "flight": get_text("ewf-flight-number"),
                        "airline": get_text("ewf-flight-airline"),
                        "location": get_text("ewf-flight-location"),
                        "details": get_text("ewf-flight-details"),
                    }
                )
    if data:
        out_path = write_JSON(data, "bay")
        print(f"Saved BAY: {len(data)} flights -> {out_path}")
    else:
        print("Failed BAY: no flights found")
    return data

# CND
def parse_cnd():
    flights: list[dict] = []
    base_date_iso = now_ro.date().isoformat()
    LUNI = {
        "Jan": 1, "Feb": 2, "Mar": 3, "Apr": 4, "May": 5, "Jun": 6,
        "Jul": 7, "Aug": 8, "Sep": 9, "Oct": 10, "Nov": 11, "Dec": 12,
    }
    for direction in ["arrivals", "departures"]:
        url = f"https://www.mk-airport.ro/en/{direction}"
        response = requests.get(url)
        response.raise_for_status()
        soup = BeautifulSoup(response.content, "html.parser")
        rows = soup.select("table.flights-data tbody tr")
        for tr in rows:
            cols = tr.find_all("td")
            if len(cols) < 7:
                continue

            # data
            date_tag = cols[0].get_text(strip=True)
            zi, luna, an = date_tag.split()
            date_iso = dt(int(an), LUNI[luna], int(zi)).date().isoformat()

            if base_date_iso != date_iso:
                continue

            # ora, oras, operator aerian
            time_str = cols[4].get_text(strip=True)
            city = cols[1].get_text(strip=True)
            airline = cols[2].get_text(strip=True)

            # flight number
            flight_number = cols[3].get_text(strip=True)
            if direction == "arrivals":
                flight_code = flight_number[:-2]
            else:
                flight_code = flight_number[:-3] + flight_number[-1:]

            flights.append(
                {
                    "flight": flight_code,
                    "direction": direction,
                    "date": date_iso,
                    "time": time_str,
                    "city": city,
                    "airline": airline,
                }
            )
    if flights:
        out_path = write_JSON(flights, "cnd")
        print(f"Saved CND: {len(flights)} flights -> {out_path}")
    else:
        print("Failed CND: no flights retrieved")
    return flights

# SUJ
def parse_suj():
    base_date = (
        now_ro.date() if now_ro.hour >= 6 else (now_ro.date() - timedelta(days=1))
    )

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

        flights.append(
            {
                "flight": "W93650" if "sosire" in direction_raw else "W93649",
                "direction": "arrivals" if "sosire" in direction_raw else "departures",
                "date": date_iso,
                "time": time_str,
                "scheduledAt": scheduled_at,
                "city": "London (LTN)" if city == 'Londra' else "",
                "airline": airline,
            }
        )

    if flights:
        flights = filter_06_to_06(flights, base_date, key="scheduledAt")
        print(f"[DEBUG] Total SUJ flights after 06:00-06:00 filter: {len(flights)}")
        if len(flights) == 0:
            print("SUJ: no flights retrieved")
        else:
            out_path = write_JSON(flights, "suj")
            print(f"Saved SUJ: {len(flights)} flights -> {out_path}")
    else:
        print("Failed SUJ: no flights retrieved")

    return flights

#SBZ
def parse_sbz():
    base_date = (
            now_ro.date() if now_ro.hour >= 6 else (now_ro.date() - timedelta(days=1))
        )
    next_date = base_date + timedelta(days=1)
    base_str = base_date.strftime("%d.%m.%Y")
    next_str = next_date.strftime("%d.%m.%Y")
    
    url = "https://www.sibiuairport.ro/en/informatii-zboruri/toate/"
    response = requests.get(url, timeout=25)
    response.raise_for_status()

    soup = BeautifulSoup(response.content, "html.parser")
    rows = soup.select('[id="#acordion_sosiri"] tr.row_info')

    flights: list[dict] = []
    
    for tr in rows:
        cols = tr.find_all("td")
        if len(cols) < 12:
            continue

        time_tag = cols[0].find("time")
        
        raw_date = cols[1].get_text(strip=True)
        date_iso = str(raw_date).replace("/",".")
        
        city_list_origin = cols[2].get_text(separator=" ",strip=True).split()
        city = city_list_origin[1]
        iata = city_list_origin[0]
        city_origin = city + " ("+ iata +")"
        
        city_list_destination = cols[3].get_text(separator=" ",strip=True).split()
        city = city_list_destination[1]
        iata = city_list_destination[0]
        city_destination = city + " ("+ iata +")"
        
        flight_number = cols[4].get_text(strip=True)
        airline_raw = cols[5].find("img")
        airline = str(airline_raw.get("alt","")).strip() if airline_raw else "-"
        time_list = cols[6].get_text(separator=" ",strip=True).split()
        time = time_list[1] if len(time_list) > 1 and is_hour_minute(time_list[1]) else "-" 
        status = cols[11].get_text(strip=True)
        
        #print(city_origin,date_iso,time,city_destination,flight_number,airline,status)
        # Keep only [base_date 06:00, next_date 06:00) in local RO time
        if time == "-":
            continue
        in_window = (
            (date_iso == base_str and time >= "06:00")
            or (date_iso == next_str and time < "06:00")
        )
        if not in_window:
            continue
        
        flights.append(
            {
                "flight": flight_number,
                "origin": city_origin,
                "destination": city_destination,
                "date": date_iso,
                "time": time,
                "city": city,
                "airline": airline,
                "status": status,
            }
        )

    if flights:
        out_path = write_JSON(flights, "sbz")
        print(f"Saved SBZ: {len(flights)} flights -> {out_path}")
    else:
        print("Failed SBZ: no flights retrieved")

    return flights

#TGM
def parse_tgm():
    data = []
    today_str = now_ro.strftime("%d.%m.%Y")
    tomorrow_str = (now_ro + timedelta(days=1)).strftime("%d.%m.%Y")

    for direction in ["sosiri", "plecari"]:
        url = f"https://aeroportultransilvania.ro/{direction}/"
        response = requests.get(url)
        response.raise_for_status()
        soup = BeautifulSoup(response.content, "html.parser")
        items = soup.select("div.ewf-schedule__flights ul.list li")
        for li in items:

            def get_text(cls: str) -> str:
                elem = li.find("span", class_=cls)
                return elem.get_text(strip=True) if elem else ""

            flight_date = get_text("ewf-flight-date")
            flight_time = get_text("ewf-flight-time")

            if flight_date == today_str or (
                flight_date == tomorrow_str and flight_time < "06:00"
            ):
                data.append(
                    {
                        "direction": "arrival" if direction == "sosiri" else "departure",
                        "date": flight_date,
                        "time": flight_time,
                        "flight": get_text("ewf-flight-number"),
                        "airline": get_text("ewf-flight-airline"),
                        "location": get_text("ewf-flight-location"),
                        "details": get_text("ewf-flight-details"),
                    }
                )
    if data:
        out_path = write_JSON(data, "tgm")
        print(f"Saved TGM: {len(data)} flights -> {out_path}")
    else:
        print("Failed TGM: no flights found")
    return data

if __name__ == "__main__":
    parse_clj()
    parse_cra()
    parse_bay()
    parse_bcm()
    parse_suj()
    parse_ghv()
    parse_cnd()
    parse_ias()
    parse_omr()
    parse_sbz()
    parse_tgm()
    # pass
