# mensa_mattermost_cron.py
"""
Mensa → Mattermost poster (Railway-ready)

Posts the daily menu from one OpenMensa canteen to a Mattermost channel
via Incoming Webhook every weekday (Mon–Fri) at 10:00 Europe/Berlin.

ENV:
  MATTERMOST_WEBHOOK  (required) Mattermost Incoming Webhook URL
  MENSA_ID            (optional) OpenMensa canteen ID; default 1779
  TIMEZONE            (optional) IANA TZ; default Europe/Berlin
  POST_HOUR           (optional) 0–23; default 10
  POST_MIN            (optional) 0–59; default 0
  WEEKDAYS            (optional) cron day_of_week (e.g. 'mon-fri'); default mon-fri

Deps: requests, APScheduler, python-dotenv (optional for local .env), tzdata (if needed)
"""

from __future__ import annotations

import os
import sys
import time
import logging
from typing import Dict, List, Optional
from datetime import date, datetime
from zoneinfo import ZoneInfo

import requests
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

try:
    # Optional for local development; harmless on Railway
    from dotenv import load_dotenv
    load_dotenv()
except Exception:
    pass

# -------------------- Config --------------------
OPENMENSA_BASE = "https://openmensa.org/api/v2"

MATTERMOST_WEBHOOK = os.getenv("MATTERMOST_WEBHOOK")
if not MATTERMOST_WEBHOOK:
    print("Error: MATTERMOST_WEBHOOK is required (Mattermost Incoming Webhook URL).")
    sys.exit(1)

MENSA_ID_STR = os.getenv("MENSA_ID", "1779")  # default to Institutsviertel (1779)
try:
    MENSA_ID = int(MENSA_ID_STR)
except ValueError:
    print("Error: MENSA_ID must be an integer.")
    sys.exit(1)

TZ_NAME = os.getenv("TIMEZONE", "Europe/Berlin")
try:
    TZ = ZoneInfo(TZ_NAME)
except Exception:
    print(f"Warning: timezone '{TZ_NAME}' not found. Falling back to Europe/Berlin.")
    TZ = ZoneInfo("Europe/Berlin")

POST_HOUR = int(os.getenv("POST_HOUR", "10"))
POST_MIN = int(os.getenv("POST_MIN", "0"))
WEEKDAYS = os.getenv("WEEKDAYS", "mon-fri")  # APScheduler Cron day_of_week format

# -------------------- Logging --------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger("mensa_mattermost")

# -------------------- OpenMensa --------------------
def fetch_canteen_info(canteen_id: int) -> Optional[Dict]:
    url = f"{OPENMENSA_BASE}/canteens/{canteen_id}"
    try:
        r = requests.get(url, timeout=15)
        r.raise_for_status()
        return r.json()
    except Exception as e:
        logger.error("Error fetching canteen info: %s", e)
        return None

def fetch_meals_for(canteen_id: int, day: date) -> Optional[List[Dict]]:
    url = f"{OPENMENSA_BASE}/canteens/{canteen_id}/days/{day.isoformat()}/meals"
    try:
        r = requests.get(url, timeout=20)
        if r.status_code == 404:
            return []  # no menu for that day
        r.raise_for_status()
        return r.json()
    except Exception as e:
        logger.error("Error fetching meals: %s", e)
        return None

# -------------------- Rendering --------------------
def build_message(canteen: Optional[Dict], canteen_id: int, day: date, meals: Optional[List[Dict]]) -> str:
    name = (canteen or {}).get("name", f"Mensa {canteen_id}")
    city = (canteen or {}).get("city", "")
    header = f"🍽 **{name}**" + (f" ({city})" if city else "") + f" — {day}"

    if meals is None:
        return f"{header}\n⚠️ Fehler beim Laden des Menüs."
    if not meals:
        return f"{header}\nKein Menü verfügbar."

    lines = []
    for m in meals:
        cat = (m.get("category") or "Menü").strip()
        title = (m.get("name") or "n/a").strip()
        prices = m.get("prices") or {}
        students = prices.get("students")
        price = f" ({students}€)" if students is not None else ""
        lines.append(f"- **{cat}**: {title}{price}")

    return header + "\n" + "\n".join(lines)

# -------------------- Mattermost --------------------
def post_to_mattermost(text: str) -> bool:
    try:
        r = requests.post(MATTERMOST_WEBHOOK, json={"text": text}, timeout=20)
        r.raise_for_status()
        logger.info("Posted to Mattermost.")
        return True
    except Exception as e:
        logger.error("Failed to post to Mattermost: %s", e)
        return False

# -------------------- Job --------------------
def job_post_menu() -> None:
    now = datetime.now(TZ)
    # Only Mon–Fri if WEEKDAYS is mon-fri (the scheduler already filters, but this is harmless)
    logger.info("Running job for canteen %s at %s", MENSA_ID, now.isoformat())

    today = now.date()
    canteen = fetch_canteen_info(MENSA_ID)
    meals = fetch_meals_for(MENSA_ID, today)
    text = build_message(canteen, MENSA_ID, today, meals)
    post_to_mattermost(text)

# -------------------- Main --------------------
def main() -> None:
    logger.info(
        "Starting Mensa → Mattermost poster: canteen=%s, tz=%s, schedule=%s %02d:%02d",
        MENSA_ID, TZ.key, WEEKDAYS, POST_HOUR, POST_MIN
    )

    sched = BackgroundScheduler(timezone=str(TZ))
    sched.add_job(
        job_post_menu,
        trigger=CronTrigger(day_of_week=WEEKDAYS, hour=POST_HOUR, minute=POST_MIN),
        id="mensa_daily",
        replace_existing=True,
    )
    sched.start()

    # Do NOT auto-post on startup (avoid duplicate posts during restarts).
    try:
        while True:
            time.sleep(60)
    except (KeyboardInterrupt, SystemExit):
        logger.info("Shutting down…")
        sched.shutdown()

if __name__ == "__main__":
    main()
