"""Sends today's birthday and work anniversary emails.

GitHub runs this every morning (.github/workflows/daily-emails.yml), so wishes go
out on weekends too. The portal also sends them when the first person opens it, and
the Email Log tab makes sure each email goes out only once.
"""
import json
import os
import sys

import gspread
from google.oauth2.service_account import Credentials

import hr_core as hr


def main():
    missing = [n for n in ("GOOGLE_SERVICE_ACCOUNT", "SMTP_EMAIL", "SMTP_PASSWORD") if not os.environ.get(n)]
    if missing:
        sys.exit("Add these repository secrets first: " + ", ".join(missing))
    creds = Credentials.from_service_account_info(
        json.loads(os.environ["GOOGLE_SERVICE_ACCOUNT"]),
        scopes=["https://www.googleapis.com/auth/spreadsheets"])
    mailer = hr.Mailer(os.environ["SMTP_EMAIL"], os.environ["SMTP_PASSWORD"],
                       os.environ.get("SMTP_HOST") or "smtp.gmail.com", os.environ.get("SMTP_PORT") or 587)
    sent = hr.send_daily_wishes(hr.SheetStore(gspread.authorize(creds)), mailer)
    print(f"Emails sent today by this run: {len(sent)}")


if __name__ == "__main__":
    main()
