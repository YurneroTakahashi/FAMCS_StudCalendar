import os

from dotenv import load_dotenv

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN")
GOOGLE_SHEET_ID = os.getenv("SPREADSHEET_ID")
TIMEZONE = os.getenv("TIMEZONE", "Europe/Minsk")
ADMIN_IDS = list(map(int, os.getenv("ADMIN_IDS").split(",")))

MAILING_DELAY = 0.5
