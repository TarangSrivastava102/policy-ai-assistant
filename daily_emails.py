"""Sends the portal's automatic emails: birthdays, work anniversaries, feedback calls,
variable pay on the 23rd, the month-end attendance report and reminders.

GitHub runs this every morning and evening (.github/workflows/daily-emails.yml), so emails
also go out on days when nobody opens the portal. The portal itself sends anything that is
due when someone signs in, and the Email Log tab makes sure each email goes out only once.
"""
import json
import os

import gspread
from google.oauth2.service_account import Credentials

import hr_core as hr


def main():
    missing = [n for n in ("GOOGLE_SERVICE_ACCOUNT", "SMTP_EMAIL", "SMTP_PASSWORD") if not os.environ.get(n)]
    if missing:
        # Not an error: without these the portal still sends the emails when someone signs in.
        print("Skipped. To use this schedule, add these repository secrets: " + ", ".join(missing))
        return
    creds = Credentials.from_service_account_info(
        json.loads(os.environ["GOOGLE_SERVICE_ACCOUNT"]),
        scopes=["https://www.googleapis.com/auth/spreadsheets"])
    mailer = hr.Mailer(os.environ["SMTP_EMAIL"], os.environ["SMTP_PASSWORD"],
                       os.environ.get("SMTP_HOST") or "smtp.gmail.com", os.environ.get("SMTP_PORT") or 587)
    sent = hr.send_scheduled_emails(hr.SheetStore(gspread.authorize(creds)), mailer)
    print(f"Emails sent today by this run: {len(sent)}")


if __name__ == "__main__":
    main()
