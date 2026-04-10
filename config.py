# config.py
import os
from dotenv import load_dotenv
load_dotenv()

BOT_TOKEN         = os.getenv("BOT_TOKEN")
DB_PATH           = os.getenv("DB_PATH", "jobradar.db")
FREE_ALERT_LIMIT  = 2
PRO_MONTHLY_PRICE = 500
PRO_YEARLY_PRICE  = 4200
PRO_YEARLY_SAVING = 1800
ADMIN_IDS = set(
    int(i.strip())
    for i in os.getenv("ADMIN_IDS", "").split(",")
    if i.strip().isdigit()
)

