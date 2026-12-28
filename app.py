import ast
import base64
import calendar
import importlib
import io
import json
import re
import threading
import uuid
from datetime import date, timedelta
from html import escape
from pathlib import Path

import pandas as pd
import streamlit as st
from pypdf import PdfReader

import hr_core as hr

# After a GitHub update, Streamlit can run the new app.py with the old hr_core.py
# still in memory. Load hr_core.py again whenever the file has changed.
_hr_file_time = Path(hr.__file__).stat().st_mtime_ns
if getattr(hr, "loaded_file_time", None) != _hr_file_time:
    importlib.reload(hr)
    hr.loaded_file_time = _hr_file_time

from hr_core import APPROVED, CANCELLED, COMP_OFF, CASUAL, HR_EMAIL, PENDING, REJECTED

# Optional Google integrations
try:
    import gspread
    from google.oauth2.service_account import Credentials
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaIoBaseUpload
    GOOGLE_LIBS_AVAILABLE = True
except Exception:
    GOOGLE_LIBS_AVAILABLE = False

APP_DIR = Path(__file__).parent
LOGO = APP_DIR / "logo.png"

st.set_page_config(
    page_title="Germane Media HR Portal",
    page_icon=str(LOGO) if LOGO.exists() else ":material/groups:",
    layout="wide",
    initial_sidebar_state="auto",
)

# ============================================================
# CONFIGURATION
# (leave, attendance and email rules are in hr_core.py)
# ============================================================
COMPANY_DOMAIN = hr.COMPANY_DOMAIN
HR_BOOKING_URL = "https://calendar.app.google/wjkBcfyeAgKqCRUVA"
DIRECT_GOOGLE_CHAT_HR = "https://chat.google.com/dm/tarang@thegermanemedia.com"
POLICY_PDF = "GERMANE_MEDIA_LLC_POLICY_DOCUMENT.pdf"
GEMINI_MODEL = "gemini-3.6-flash"

REIMBURSEMENT_CUTOFF_DAY = 22

# Wi-Fi, Gym/Health and Course: 1 invoice per month, ₹1,000 cap.
# Other: multiple invoices, no ₹1,000 cap.
REIMBURSEMENT_TYPES = {
    "Wi-Fi / Internet": {"monthly_limit": 1000, "max_invoices": 1},
    "Gym / Health": {"monthly_limit": 1000, "max_invoices": 1},
    "Course": {"monthly_limit": 1000, "max_invoices": 1},
    "Other Reimbursement": {"monthly_limit": None, "max_invoices": None},
}

REIMBURSEMENT_SHEET_NAME = "Germane Media - Employee Reimbursements"
# Folder inside the Shared Drive. Service accounts have no personal Drive storage.
REIMBURSEMENT_DRIVE_FOLDER_ID = "1Qrozesa14l5UPoCqU-zdVfR0GDNHRTum"
LEAVE_DOCUMENT_FOLDER_NAME = "Leave Documents"  # created inside the folder above

JOB_REFERRAL_SHEET_NAME = "Germane Media - Job Referrals"
JOB_REFERRAL_DRIVE_FOLDER_ID = "1CNwDzA4ujA2n2xV34vbtMjbqyHlYYnee"

# ============================================================
# LOOK AND FEEL (colours for buttons and inputs are in .streamlit/config.toml)
# ============================================================
st.html("""
<style>
:root { --ink:#1f2437; --soft:#666d84; --line:#e1e4ed; --navy:#262a40; --blue:#0f6cbd;
        --good:#13804a; --bad:#c4314b; --warn:#a86200; --info:#6a4bc4; --hol:#1c7ea8; }
.stApp { background:#eef0f5; }
#MainMenu, footer, [data-testid="stAppDeployButton"], [data-testid="stStatusWidget"], [data-testid="stToolbarActions"] { display:none !important; }
[data-testid="stHeader"], [data-testid="stToolbar"] { background:transparent; pointer-events:none; }
[data-testid="stHeader"] button { pointer-events:auto; }
[data-testid="stMainBlockContainer"] { max-width:1280px; padding:2.2rem 2rem 4rem; }
[data-testid="stSidebar"] { background:#262a40; }
[data-testid="stSidebarNav"] a { border-radius:7px; }
[data-testid="stSidebar"] a[data-testid="stSidebarNavLink"][aria-current="page"] { background:#424868; }

/* Every bordered container is a white card */
.stVerticalBlock:has(> .stElementContainer .card-mark), div[class*="st-key-card"] {
  background:#fff; border:1px solid var(--line); border-radius:10px; padding:18px 20px; }
div[class*="st-key-card"] { box-shadow:0 1px 2px rgba(31,36,55,.04); }

.pg-title { font-size:24px; font-weight:700; color:var(--ink); line-height:1.25; margin:0; }
.pg-sub { color:var(--soft); font-size:14px; margin-top:4px; }
.hd { font-size:16px; font-weight:700; color:var(--ink); margin:0 0 2px; }
.sub { font-size:13px; color:var(--soft); }
.panel { background:#fff; border:1px solid var(--line); border-radius:10px; padding:18px 20px; color:var(--ink); }
.empty { color:var(--soft); font-size:14px; padding:14px 0 4px; }

.cover { background:linear-gradient(100deg,#262a40 0%,#31406b 60%,#2f6690 100%); border-radius:10px; color:#fff;
  padding:26px 28px; display:flex; justify-content:space-between; align-items:center; gap:20px; }
.cover .hi { font-size:24px; font-weight:700; line-height:1.25; }
.cover .dt { color:#d3daee; font-size:14px; margin-top:5px; }
.cover .right { text-align:right; font-size:13px; color:#d3daee; white-space:nowrap; }
.cover .right b { color:#fff; font-size:15px; display:block; }

.party { display:flex; align-items:center; gap:14px; background:#fff6e3; border:1px solid #f1d9a5; color:#5b3b00;
  border-radius:10px; padding:12px 18px; margin-bottom:8px; font-size:15px; }
.party.b { background:#fdeef5; border-color:#f3c6db; color:#7c1f4d; }
.party .ic { font-size:24px; }

.ava { width:38px; height:38px; min-width:38px; border-radius:9px; display:inline-flex; align-items:center;
  justify-content:center; font-weight:700; font-size:14px; }
.ava.xl { width:76px; height:76px; font-size:27px; border-radius:14px; }
.me { text-align:center; color:var(--ink); }
.me .nm { font-weight:700; font-size:16px; margin-top:10px; }
.person { display:flex; align-items:center; gap:12px; padding:9px 0; border-bottom:1px solid #f0f2f7; color:var(--ink); }
.person:last-child { border-bottom:0; }
.person .g { flex:1; min-width:0; }
.person .n { font-weight:600; font-size:14px; }
.person .d { font-size:13px; color:var(--soft); overflow-wrap:anywhere; }
.grid { display:grid; grid-template-columns:repeat(auto-fill,minmax(270px,1fr)); gap:12px; }
.grid .person { background:#fff; border:1px solid var(--line); border-radius:10px; padding:13px 15px; align-items:flex-start; }

.tiles { display:grid; grid-template-columns:repeat(auto-fit,minmax(150px,1fr)); gap:12px; }
.tile { background:#fff; border:1px solid var(--line); border-radius:10px; padding:14px 16px; color:var(--ink); }
.tile .v { font-size:25px; font-weight:700; line-height:1.2; }
.tile .l { font-size:13px; color:var(--soft); }

.t-good { color:var(--good); } .t-bad { color:var(--bad); } .t-warn { color:var(--warn); } .t-info { color:var(--info); }
.t-holiday { color:var(--hol); } .t-weekend { color:#94670f; } .t-muted { color:var(--soft); }
.st { font-weight:600; font-size:13px; white-space:nowrap; }
.pill { display:inline-block; font-size:12px; font-weight:600; padding:2px 9px; border-radius:20px; background:#eef0f5; margin:2px 4px 2px 0; }
.pill.t-good { background:#e4f5ec; } .pill.t-bad { background:#fdebee; } .pill.t-warn { background:#fff2dc; } .pill.t-info { background:#f0ebfc; }

.week { display:grid; grid-template-columns:repeat(7,minmax(0,1fr)); gap:8px; margin-top:12px; }
.week > div { border-top:3px solid #dfe3ee; padding-top:9px; font-size:13px; min-width:0; }
.week > div.now { border-color:var(--blue); }
.week .dn { color:var(--soft); } .week .dn b { color:var(--ink); }
.week .st { white-space:normal; }

.att { width:100%; border-collapse:collapse; font-size:14px; color:var(--ink); }
.att th { text-align:left; font-weight:600; color:var(--soft); font-size:13px; padding:8px 10px; background:#f5f6fa; }
.att td { padding:11px 10px; border-bottom:1px solid #eef0f5; vertical-align:middle; }
.att tr.now td { background:#f3f8fd; }
.scroll { overflow-x:auto; }
.bar { position:relative; height:8px; background:#eef0f5; border-radius:6px; min-width:180px; }
.bar i { position:absolute; top:0; height:8px; border-radius:6px; background:#35a874; }
.bar i.late { background:#e0a13a; }

.kv { display:grid; grid-template-columns:repeat(auto-fit,minmax(210px,1fr)); gap:14px 24px; color:var(--ink); }
.kv span { display:block; font-size:13px; color:var(--soft); } .kv b { font-weight:600; font-size:14px; overflow-wrap:anywhere; }
.ann { padding:13px 0; border-bottom:1px solid #f0f2f7; color:var(--ink); } .ann:last-child { border-bottom:0; }
.ann .t { font-weight:700; font-size:15px; } .ann .m { font-size:14px; margin-top:5px; line-height:1.55; overflow-wrap:anywhere; }

@media (max-width:760px) {
  [data-testid="stMainBlockContainer"] { padding:3.2rem .9rem 4rem; }
  .cover { flex-direction:column; align-items:flex-start; } .cover .right { text-align:left; }
  .att th:nth-child(3), .att td:nth-child(3) { display:none; } .att td, .att th { padding:10px 7px; } .att td:nth-child(-n+4) { white-space:nowrap; }
  .week { grid-template-columns:repeat(auto-fill,minmax(88px,1fr)); }
}
</style>
""")


# ============================================================
# HELPERS
# ============================================================
def add_months(year, month, months_to_add):
    total = year * 12 + (month - 1) + months_to_add
    return total // 12, total % 12 + 1


def month_key(year, month):
    return f"{year:04d}-{month:02d}"


def month_label(year, month):
    return f"{calendar.month_name[month]} {year}"


def month_index(year, month):
    return year * 12 + month - 1


def parse_month_key(value):
    y, m = value.split("-")
    return int(y), int(m)


def current_submission_month():
    today = hr.now_ist().date()
    if today.day > REIMBURSEMENT_CUTOFF_DAY:
        return add_months(today.year, today.month, 1)
    return today.year, today.month


def calculate_eligible(reimbursement_type, amount):
    limit = REIMBURSEMENT_TYPES[reimbursement_type]["monthly_limit"]
    return amount if limit is None else min(amount, limit)


def get_secret(name, default=None):
    try:
        return st.secrets.get(name, default)
    except Exception:
        return default


@st.cache_resource(show_spinner=False)
def google_clients():
    if not GOOGLE_LIBS_AVAILABLE:
        raise RuntimeError(
            "Google integration libraries are not installed. "
            "Add gspread, google-auth and google-api-python-client to requirements.txt."
        )

    raw = get_secret("google_service_account")
    if not raw:
        raise RuntimeError(
            "google_service_account is missing from Streamlit Secrets."
        )

    if isinstance(raw, dict):
        info = dict(raw)
    elif isinstance(raw, str):
        # Handle both a JSON string and a Python-dict-style string.
        try:
            info = json.loads(raw)
        except json.JSONDecodeError:
            try:
                info = ast.literal_eval(raw)
            except (ValueError, SyntaxError) as exc:
                raise RuntimeError(
                    "google_service_account secret could not be parsed. "
                    "Please check the [google_service_account] section in Streamlit Secrets."
                ) from exc
        if not isinstance(info, dict):
            raise RuntimeError(
                "google_service_account secret must contain service-account fields."
            )
    else:
        info = dict(raw)

    scopes = [
        "https://www.googleapis.com/auth/spreadsheets",
        "https://www.googleapis.com/auth/drive",
    ]

    creds = Credentials.from_service_account_info(
        info,
        scopes=scopes
    )

    gc = gspread.authorize(creds)

    drive = build(
        "drive",
        "v3",
        credentials=creds,
        cache_discovery=False
    )

    return gc, drive

# ------------------------------------------------------------
# HR data (one Google Sheet, re-read at most once a minute)
# ------------------------------------------------------------
# The column list is part of the cache key, so an update that adds columns or
# tabs reconnects and creates them instead of reusing the old connection.
COLUMNS = json.dumps(hr.SCHEMA)


@st.cache_resource(show_spinner="Connecting to Google Sheets...")
def open_store(columns):
    return hr.SheetStore(google_clients()[0])


def get_store():
    return open_store(COLUMNS)


@st.cache_resource(ttl=60, show_spinner=False)
def read_data(columns):
    return hr.Data(get_store().read_all())


def load_data():
    return read_data(COLUMNS)


def refresh():
    read_data.clear()


def log_activity(action, email="", name="", details=""):
    """Add a line to the Activity Log tab. The change itself stands even if this fails."""
    try:
        get_store().append(hr.ACTIVITY, {"Time": hr.stamp(), "Done By": ME.name, "Action": action, "Employee Email": email,
                                         "Employee Name": name, "Details": str(details)[:1000]})
    except Exception as exc:
        print(f"Activity log failed: {exc}")


def get_mailer():
    return hr.Mailer(get_secret("SMTP_EMAIL"), get_secret("SMTP_PASSWORD"),
                     get_secret("SMTP_HOST", "smtp.gmail.com"), get_secret("SMTP_PORT", 587))


def portal_url():
    try:
        parts = st.context.url.split("/")
        return "/".join(parts[:3])
    except Exception:
        return None


def portal_button(label="Open HR Portal"):
    url = portal_url()
    return (label, url) if url else None


def flash(message, icon=":material/check_circle:"):
    """Show a message after the page reloads."""
    st.session_state.setdefault("flash", []).append((message, icon))


def show_flash():
    for message, icon in st.session_state.pop("flash", []):
        st.toast(message, icon=icon)


def notify(recipients, subject, rows, kicker, intro, accent="#0f6cbd", reply_to=None, attachments=()):
    """Send a details email. The saved record stands even if the email fails."""
    recipients = [r for r in dict.fromkeys(recipients) if r]
    try:
        mailer = get_mailer()
        html = hr.email_layout(kicker, subject, hr.paragraphs(intro) + hr.detail_table(rows),
                               accent=accent, button=portal_button())
        failed = mailer.send([mailer.build(r, subject, hr.as_text(subject, rows, intro), html,
                                           reply_to=reply_to, attachments=attachments) for r in recipients])
        if failed:
            flash("Saved, but the email could not be delivered to " + ", ".join(f[0] for f in failed) + ".",
                  ":material/warning:")
        return not failed
    except Exception as exc:
        flash(f"Saved, but the email could not be sent: {exc}", ":material/warning:")
        return False


def card(key):
    return st.container(key=f"card_{key}")


def page_header(title, subtitle):
    st.html(f'<div class="pg-title">{escape(title)}</div><div class="pg-sub">{escape(subtitle)}</div>')


def heading(title, subtitle=""):
    st.html(f'<div class="hd">{escape(title)}</div>' + (f'<div class="sub">{escape(subtitle)}</div>' if subtitle else ""))


AVATAR_COLOURS = [("#dbeafb", "#0b4f8a"), ("#e2f3e8", "#12653b"), ("#fbe6ee", "#8d2453"),
                  ("#efe8fb", "#54379c"), ("#fdeed5", "#7c4a00"), ("#dcf1f4", "#0c5d6b")]


def avatar(name, big=False):
    letters = "".join(w[0] for w in name.split() if w[0].isalnum())[:2].upper() or "?"
    bg, fg = AVATAR_COLOURS[sum(map(ord, name)) % len(AVATAR_COLOURS)]
    return f'<span class="ava{" xl" if big else ""}" style="background:{bg};color:{fg}">{escape(letters)}</span>'


def person(emp, line, right="", tone="muted"):
    status = f'<span class="st t-{tone}">{escape(right)}</span>' if right else ""
    return (f'<div class="person">{avatar(emp.name)}<div class="g"><div class="n">{escape(emp.name)}</div>'
            f'<div class="d">{line}</div></div>{status}</div>')


def tiles(items):
    st.html('<div class="tiles">' + "".join(
        f'<div class="tile"><div class="v">{escape(str(v))}</div><div class="l">{escape(l)}</div></div>'
        for l, v in items) + "</div>")


STATUS_TONE = {PENDING: "warn", APPROVED: "good", REJECTED: "bad", CANCELLED: "muted"}


def pill(text, tone="muted"):
    return f'<span class="pill t-{tone}">{escape(text)}</span>'


def need_data():
    """Load the HR sheet, or explain the problem and stop this page."""
    try:
        return load_data()
    except Exception as exc:
        st.error(f"The HR data could not be loaded from Google Sheets. Please refresh in a minute or contact HR. Details: {exc}")
        st.stop()


def current_employee(data):
    return data.by_email.get(ME.email) or ME


@st.cache_resource(show_spinner=False)
def start_scheduled_emails(slot):
    """Send automatic emails that are due, in the background. Runs once in the morning and once in the evening."""
    store, mailer = get_store(), get_mailer()

    def job():
        try:
            hr.send_scheduled_emails(store, mailer)
        except Exception as exc:
            print(f"Automatic emails failed: {exc}")

    threading.Thread(target=job, daemon=True).start()
    return True


def my_tasks(data):
    """Open onboarding and exit tasks this person has to do. HR's own tasks are on the Onboarding and exit page."""
    return [r for r in data.raw[hr.TASKS] if r["Status"] == PENDING and r["Owner"] != "HR" and data.task_owner(r) == ME.email]


def finish_task(task):
    done = get_store().update(hr.TASKS, {"Task ID": task["Task ID"], "Status": PENDING},
                              {"Status": "Done", "Done By": ME.name, "Done At": hr.stamp()})
    if done:
        log_activity(f"{task['Process']} task done", task["Employee Email"], task["Employee Name"], task["Task"])
        flash("Task marked as done.")
    refresh()


def task_list(tasks, where, today):
    for r in tasks:
        a, b = st.columns([5, 1.3], vertical_alignment="center")
        due = hr.parse_date(r["Due"])
        late = r["Status"] == PENDING and due and due < today
        state = f'Done by {r["Done By"]}, {r["Done At"][:10]}' if r["Status"] != PENDING else f"Due {hr.fmt_date(due)}"
        a.html(f'<div class="person"><div class="g"><div class="n">{escape(r["Task"])}</div><div class="d">{escape(r["Owner"])}. '
               f'<span class="{"st t-bad" if late else ""}">{escape(state)}</span></div></div></div>')
        if r["Status"] == PENDING:
            b.button("Mark done", key=f"task_{where}_{r['Task ID']}", width="stretch", on_click=finish_task, args=(r,))


# ============================================================
# HOME
# ============================================================
def work_timer(row, now):
    """Live clock of time worked today. It pauses during breaks and after check-out."""
    worked = max(0, int((hr.span_minutes(row, now) - hr.break_minutes(row, now)) * 60)) if row.get("Check In") else 0
    running = bool(row.get("Check In")) and not row.get("Check Out") and not (row.get("Break Start") and not row.get("Break End"))
    st.iframe(f"""
      <style>html, body {{ margin:0; overflow:hidden; }}</style>
      <div id="t" style="height:50px;display:flex;justify-content:center;gap:7px;align-items:center;font:600 21px system-ui,sans-serif;color:#1f2437"></div>
      <script>
        const base={worked}, run={str(running).lower()}, t0=Date.now(), el=document.getElementById("t");
        const box=v=>'<span style="background:#eef0f5;border-radius:7px;padding:7px 9px;min-width:27px;text-align:center">'+String(v).padStart(2,"0")+'</span>';
        function draw(){{const s=base+(run?Math.floor((Date.now()-t0)/1000):0);
          el.innerHTML=[Math.floor(s/3600),Math.floor(s/60)%60,s%60].map(box).join(":");}}
        draw(); if(run) setInterval(draw,1000);
      </script>""", height=50)


def punch(action):
    """Record a check-in, break or check-out against the latest sheet data."""
    store, now = get_store(), hr.now_ist()
    day, clock = now.date().isoformat(), now.strftime("%H:%M:%S")
    match = {"Employee Email": ME.email, "Date": day}
    row = hr.find_row(store.read_all()[hr.DAILY], match)
    refresh()
    if action == "in":
        if row and row.get("Check In"):
            flash("You have already checked in today.", ":material/info:")
        else:
            entry = {"Check In": clock, "Status": "Present", "Last Updated": clock}
            if row:
                store.update(hr.DAILY, match, entry)
            else:
                store.append(hr.DAILY, {**match, "Employee Name": ME.name, **entry})
            flash(f"Checked in at {hr.fmt_time(now.time())}.")
        return refresh()
    if not row or not row.get("Check In") or row.get("Check Out"):
        flash("Your attendance has changed. Please check it and try again.", ":material/info:")
        return
    on_break = bool(row.get("Break Start")) and not row.get("Break End")
    if action == "break" and not on_break:
        store.update(hr.DAILY, match, {"Break Minutes": round(hr.break_minutes(row), 1), "Break Start": clock,
                                       "Break End": "", "Status": "On Break", "Last Updated": clock})
        flash("Break started.")
    elif action in ("resume", "out"):
        change = {"Last Updated": clock}
        if on_break:
            change.update({"Break Minutes": round(hr.break_minutes(row, now), 1), "Break End": clock})
        if action == "out":
            change.update({"Check Out": clock, "Status": "Completed"})
        else:
            change["Status"] = "Present"
        store.update(hr.DAILY, match, change)
        flash(f"Checked out at {hr.fmt_time(now.time())}." if action == "out" else "Welcome back. Break ended.")
    refresh()


def attendance_buttons(row, where):
    if not row.get("Check In"):
        st.button("Check in", type="primary", icon=":material/login:", width="stretch", key=f"in_{where}",
                  on_click=punch, args=("in",))
    elif not row.get("Check Out"):
        on_break = bool(row.get("Break Start")) and not row.get("Break End")
        a, b = st.columns(2)
        a.button("End break" if on_break else "Break",
                 width="stretch", key=f"break_{where}", on_click=punch, args=("resume" if on_break else "break",))
        if b.button("Check out", width="stretch", key=f"out_{where}"):
            confirm_checkout()
    else:
        st.html(f'<div class="sub" style="text-align:center">Checked in {hr.fmt_time(hr.parse_time(row["Check In"]))}, '
                f'out {hr.fmt_time(hr.parse_time(row["Check Out"]))}</div>')


@st.dialog("Check out for today?")
def confirm_checkout():
    data = need_data()
    now = hr.now_ist()
    row = data.daily.get((ME.email, now.date()), {})
    span = hr.span_minutes(row, now)
    st.write(f"You have been checked in for **{hr.fmt_minutes(span)}**, including breaks.")
    if span < hr.FULL_DAY_MINUTES:
        st.warning(f"A full day is 9 hours including lunch. You have {hr.fmt_minutes(hr.FULL_DAY_MINUTES - span)} left.")
    st.caption("You cannot check in again today. If you check out by mistake, request a correction on the Attendance page.")
    if st.button("Check out", type="primary", width="stretch"):
        punch("out")
        st.rerun()


def week_strip(data, me, today):
    start = today - timedelta(days=(today.weekday() + 1) % 7)
    cells = ""
    for i in range(7):
        day = start + timedelta(days=i)
        s = hr.day_status(me, day, data.daily.get((me.email, day)), data.leaves, data.holidays_for(me), today)
        label = s.label or ("" if day > today else "—")
        hours = ""
        if s.row.get("Check In"):
            now = hr.now_ist() if day == today else None
            hours = f'<div>{hr.fmt_minutes(hr.span_minutes(s.row, now))}</div>'
        cells += (f'<div class="{"now" if day == today else ""}"><div class="dn">{day:%a} <b>{day.day}</b></div>'
                  f'<div class="st t-{s.tone}">{escape(label)}</div>{hours}</div>')
    a, b = me.shift
    st.html(f'<div class="hd">Work schedule</div><div class="sub">{hr.fmt_range(start, start + timedelta(days=6))}, '
            f'{hr.fmt_time(a)} to {hr.fmt_time(b)}</div><div class="week">{cells}</div>')


def announcement_html(row, short=False):
    text = str(row.get("Message", ""))
    if short and len(text) > 220:
        text = text[:220].rsplit(" ", 1)[0] + "..."
    tone = "bad" if row.get("Category") == "Important" else "info"
    when = hr.parse_date(row.get("Posted At"))
    return (f'<div class="ann"><div>{pill(str(row.get("Category", "")) or "General", tone)}'
            f'<span class="sub">{hr.fmt_date(when)}, {escape(str(row.get("Posted By", "")))}</span></div>'
            f'<div class="t">{escape(str(row.get("Title", "")))}</div>'
            f'<div class="m">{escape(text).replace(chr(10), "<br>")}</div></div>')


def home_page():
    data = need_data()
    me, now = current_employee(data), hr.now_ist()
    today = now.date()

    birthdays, anniversaries = hr.celebrations(data.employees, today)
    banner = ""
    for e in birthdays:
        text = "Happy birthday to you!" if e.email == me.email else f"It is <b>{escape(e.name)}</b>'s birthday today. Send your wishes!"
        banner += f'<div class="party b"><span class="ic">🎂</span><span>{text}</span></div>'
    for e, years in anniversaries:
        span = f"{years} year" + ("s" if years > 1 else "")
        who = "You complete" if e.email == me.email else f"<b>{escape(e.name)}</b> completes"
        banner += f'<div class="party"><span class="ic">🎉</span><span>{who} {span} at Germane Media today. Congratulations!</span></div>'
    if not banner:
        banner = '<div class="party" style="background:#fff;border-color:#e1e4ed;color:#666d84"><span>No birthdays or work anniversaries today.</span></div>'
    st.html(banner)

    greeting = "Good morning" if now.hour < 12 else "Good afternoon" if now.hour < 17 else "Good evening"
    st.html(f'<div class="cover"><div><div class="hi">{greeting}, {escape(me.name.split()[0])}</div>'
            f'<div class="dt">{today:%A}, {hr.fmt_date(today)}</div></div>'
            f'<div class="right">Your team hours<b>{hr.fmt_time(me.shift[0])} to {hr.fmt_time(me.shift[1])}</b></div></div>')
    if me.missing:
        st.info(f"Your profile is missing: {', '.join(me.missing)}. HR needs to add this before you can apply for leave.",
                icon=":material/info:")

    row = data.daily.get((me.email, today), {})
    left, right = st.columns([1, 2.7], gap="medium")
    with left:
        with card("me"):
            label, tone = hr.live_status(me, row, data.leaves, data.holidays_for(me), today)
            ident = f"{escape(me.emp_id)} - " if me.emp_id else ""
            st.html(f'<div class="me">{avatar(me.name, big=True)}<div class="nm">{ident}{escape(me.name)}</div>'
                    f'<div class="sub">{escape(me.designation)}</div><div class="st t-{tone}" style="margin-top:8px">{escape(label)}</div></div>')
            work_timer(row, now)
            attendance_buttons(row, "home")
        manager = data.by_email.get(me.manager)
        if manager:
            m_label, m_tone = hr.live_status(manager, data.daily.get((manager.email, today)), data.leaves, data.holidays_for(manager), today)
            st.html(f'<div class="panel" style="padding:10px 16px">{person(manager, "Reporting manager", m_label, m_tone)}</div>')
    away = data.on_leave(today)
    with right:
        tasks = my_tasks(data)
        if tasks:
            with card("mytasks"):
                heading("Your tasks", "For " + ", ".join(sorted({"you" if r["Employee Email"] == me.email else r["Employee Name"] for r in tasks})))
                task_list(tasks, "home", today)
        waiting = len(pending_items(data)) if can_approve(data) else 0
        mine = [lv for lv in data.leaves if lv.email == me.email and lv.status == PENDING]
        items = [("Leave balance (days)", hr.fmt_days(data.balance(me, today)))] if me.type != hr.CONSULTANT else \
            [("Comp-off balance (days)", hr.fmt_days(data.comp_balance(me, today)))]
        items += [("On leave today", len(away)), ("My pending requests", len(mine))]
        if can_approve(data):
            items.append(("Waiting for my approval", waiting))
        tiles(items)
        if waiting:
            st.page_link(PAGES["approvals"], label=f"Review {waiting} pending request" + ("s" if waiting > 1 else ""),
                         icon=":material/task_alt:")
        people = ""
        for e, lv in away:
            half = f" ({lv.session.lower()})" if lv.session != "Full day" else ""
            back = lv.end + timedelta(days=1)
            while not hr.is_working_day(back, data.holidays_for(e)):
                back += timedelta(days=1)
            line = escape(e.department or e.designation or e.email)
            people += person(e, line, "Half day" + half if half else f"Back {back:%a, %d %b}", "info")
        st.html(f'<div class="panel"><div class="hd">On leave today</div>'
                f'{people or "<div class=empty>Everyone is available today.</div>"}</div>')
        with card("week"):
            week_strip(data, me, today)

    a, b = st.columns([1.6, 1], gap="medium")
    with a:
        posts = data.raw[hr.ANNOUNCEMENTS][::-1][:3]
        st.html('<div class="panel"><div class="hd">Announcements</div>' +
                ("".join(announcement_html(p, short=True) for p in posts) or '<div class="empty">No announcements yet.</div>') + "</div>")
        if posts:
            st.page_link(PAGES["announcements"], label="All announcements", icon=":material/campaign:")
    with b:
        coming = sorted((d, n) for d, n in data.holidays_for(me).items() if d >= today)[:4]
        st.html('<div class="panel"><div class="hd">Upcoming holidays</div>' + ("".join(
            f'<div class="person"><div class="g"><div class="n">{escape(n)}</div><div class="d">{hr.fmt_date(d, True)}</div></div></div>'
            for d, n in coming) or '<div class="empty">No holidays listed. HR can add them in Settings.</div>') + "</div>")
        soon = []
        for e in data.active:
            for when, what in ((e.born, "Birthday"), (e.joined, "Work anniversary")):
                due = hr.next_occurrence(when, today + timedelta(days=1))
                if due and due <= today + timedelta(days=30):
                    soon.append((due, e, what))
        soon.sort(key=lambda x: (x[0], x[1].name))
        st.html('<div class="panel"><div class="hd">Coming up in 30 days</div>' + ("".join(
            person(e, what, f"{due:%d %b}") for due, e, what in soon[:6]) or '<div class="empty">No birthdays or anniversaries.</div>') + "</div>")
        new = [e for e in data.active if e.joined and 0 <= (today - e.joined).days <= 15]
        if new:
            st.html('<div class="panel"><div class="hd">New joiners</div>' + "".join(
                person(e, escape(e.designation or e.department), f"{e.joined:%d %b}") for e in new) + "</div>")


# ============================================================
# TIME OFF
# ============================================================
def upload_leave_document(uploaded):
    _, drive = google_clients()
    query = (f"name = '{LEAVE_DOCUMENT_FOLDER_NAME}' and '{REIMBURSEMENT_DRIVE_FOLDER_ID}' in parents "
             "and mimeType = 'application/vnd.google-apps.folder' and trashed = false")
    found = drive.files().list(q=query, fields="files(id)", supportsAllDrives=True,
                               includeItemsFromAllDrives=True).execute().get("files", [])
    folder = found[0]["id"] if found else drive.files().create(
        body={"name": LEAVE_DOCUMENT_FOLDER_NAME, "mimeType": "application/vnd.google-apps.folder",
              "parents": [REIMBURSEMENT_DRIVE_FOLDER_ID]}, fields="id", supportsAllDrives=True).execute()["id"]
    media = MediaIoBaseUpload(io.BytesIO(uploaded.getvalue()), mimetype=uploaded.type or "application/octet-stream")
    created = drive.files().create(
        body={"name": f"{ME.name}_{hr.now_ist():%Y%m%d}_{uploaded.name}", "parents": [folder]},
        media_body=media, fields="id,webViewLink", supportsAllDrives=True).execute()
    return created.get("webViewLink") or f"https://drive.google.com/file/d/{created['id']}/view"


@st.dialog("Apply for leave", width="large")
def apply_leave():
    data = need_data()
    me, now = current_employee(data), hr.now_ist()
    left, right = st.columns([1.7, 1], gap="medium")
    with left:
        kinds = [CASUAL, COMP_OFF] if me.type == hr.CONSULTANT else [CASUAL]
        kind = st.selectbox("Leave type", kinds, index=len(kinds) - 1)
        applied_as = st.segmented_control("Applying as", [hr.PLANNED, hr.URGENT, hr.MEDICAL], default=hr.PLANNED) or hr.PLANNED
        a, b = st.columns(2)
        start = a.date_input("From", value=now.date() + timedelta(days=1), format="DD-MM-YYYY",
                             min_value=now.date() - timedelta(days=60), max_value=now.date() + timedelta(days=365))
        end = b.date_input("To", value=start, format="DD-MM-YYYY", key=f"leave_to_{start}",
                           min_value=start, max_value=start + timedelta(days=180))
        session = "Full day"
        if start == end:
            session = st.segmented_control("Session", ["Full day", "First half", "Second half"], default="Full day") or "Full day"
        reason = st.text_area("Reason for leave", max_chars=1000)
        document = st.file_uploader("Supporting document (optional)", type=["pdf", "jpg", "jpeg", "png"])

    days = hr.count_leave_days(start, end, session, data.holidays_for(me))
    notes, auto_lop = hr.check_notice(applied_as, start, days, now)
    paid, lop = (0.0, days) if auto_lop else data.split(me, kind, start, days)
    with right:
        have = data.comp_balance(me, start) if kind == COMP_OFF else data.balance(me, start)
        rows = [("Balance on " + hr.fmt_date(start), hr.fmt_days(have)), ("This request", hr.fmt_days(days)),
                ("Paid", hr.fmt_days(paid)), ("Leave without pay (LOP)", hr.fmt_days(lop)),
                ("Balance after", hr.fmt_days(have - paid))]
        st.html('<div class="panel">' + "".join(
            f'<div class="person"><div class="g"><div class="d">{escape(l)}</div></div><b>{v}</b></div>' for l, v in rows) + "</div>")
        for note in notes:
            st.warning(note)
        if lop and not auto_lop:
            st.warning(f"{hr.days_text(lop)} of this request will be Leave Without Pay.")
        approver = data.approver_for(me)
        st.caption(f"Goes to {data.by_email[approver].name if approver in data.by_email else approver} for approval.")
    if st.button("Submit request", type="primary", width="stretch"):
        clash = hr.overlapping(data.leaves, me.email, start, end)
        if days <= 0:
            st.error("The dates you chose are all weekends or holidays.")
        elif not reason.strip():
            st.error("Please enter a genuine reason. It is required by the leave policy.")
        elif clash:
            st.error(f"You already have a {clash[0].status.lower()} request for {hr.fmt_range(clash[0].start, clash[0].end)}.")
        else:
            with st.spinner("Submitting..."):
                try:
                    link, files = "", ()
                    if document is not None:
                        link = upload_leave_document(document)
                        files = ((document.name, document.type, document.getvalue()),)
                    get_store().append(hr.LEAVES, {
                        "Request ID": hr.new_id("LV"), "Employee Email": me.email, "Employee Name": me.name,
                        "Leave Type": kind, "Applied As": applied_as, "From": start, "To": end, "Session": session,
                        "Days": days, "Reason": reason.strip(), "Document": link, "Status": PENDING,
                        "Approver Email": approver, "Submitted At": hr.stamp(), "Policy Notes": " ".join(notes),
                        "Auto LOP": "Yes" if auto_lop else "", "Paid Days": paid, "LOP Days": lop})
                except Exception as exc:
                    st.error(f"The request could not be saved. Please try again. Details: {exc}")
                    return
                refresh()
                log_activity("Leave requested", me.email, me.name, f"{hr.fmt_range(start, end)}, {hr.days_text(days)}")
                notify([approver], f"Leave request: {me.name}, {hr.fmt_range(start, end)}",
                       [("Employee", me.name), ("Leave type", f"{kind} ({applied_as})"), ("Dates", hr.fmt_range(start, end)),
                        ("Number of days", hr.days_text(days) + (f" ({session.lower()})" if session != "Full day" else "")),
                        ("Paid / LOP", f"{hr.fmt_days(paid)} / {hr.fmt_days(lop)}"), ("Reason", reason.strip()),
                        ("Policy check", " ".join(notes))],
                       "Leave request", f"Your reportee {me.name} has requested leave. Please approve or reject it in the portal.",
                       reply_to=me.email, attachments=files)
                flash("Leave request submitted. It is not approved until your manager confirms it.")
            st.rerun()


@st.dialog("Request a compensatory day")
def apply_comp_off():
    data = need_data()
    me, today = current_employee(data), hr.now_ist().date()
    st.caption("Get approval before you work on a weekend or public holiday. The day is credited once it is approved and has a check-in.")
    day = st.date_input("Day you will work", value=today, format="DD-MM-YYYY", min_value=today - timedelta(days=30))
    reason = st.text_area("Reason", max_chars=500)
    if st.button("Submit request", type="primary", width="stretch"):
        if hr.is_working_day(day, data.holidays_for(me)):
            st.error("That is a normal working day. Choose a weekend or a public holiday.")
        elif not reason.strip():
            st.error("Please enter a reason.")
        elif any(r["Employee Email"] == me.email and hr.parse_date(r["Work Date"]) == day and r["Status"] in (PENDING, APPROVED)
                 for r in data.raw[hr.COMP_REQUESTS]):
            st.error("You already have a request for that day.")
        else:
            get_store().append(hr.COMP_REQUESTS, {
                "Request ID": hr.new_id("CO"), "Employee Email": me.email, "Employee Name": me.name, "Work Date": day,
                "Reason": reason.strip(), "Status": PENDING, "Approver Email": data.approver_for(me), "Submitted At": hr.stamp()})
            refresh()
            log_activity("Compensatory work requested", me.email, me.name, hr.fmt_date(day))
            notify([data.approver_for(me)], f"Compensatory work request: {me.name}, {hr.fmt_date(day)}",
                   [("Employee", me.name), ("Work date", hr.fmt_date(day, True)), ("Reason", reason.strip())],
                   "Compensatory request", f"Your reportee {me.name} has asked to work on a non-working day.", reply_to=me.email)
            flash("Compensatory request submitted.")
            st.rerun()


@st.dialog("Cancel this leave?")
def cancel_leave(lv):
    st.write(f"{lv.kind}, **{hr.fmt_range(lv.start, lv.end)}** ({hr.days_text(lv.days)}).")
    if lv.status == APPROVED:
        st.caption("The days go back to the balance, and everyone who was told about this leave gets an email.")
    if st.button("Cancel leave", type="primary", width="stretch"):
        done = get_store().update(hr.LEAVES, {"Request ID": lv.id, "Status": lv.status},
                                  {"Status": CANCELLED, "Decision By": ME.email, "Decided At": hr.stamp()})
        refresh()
        if done:
            log_activity("Leave cancelled", lv.email, lv.name, hr.fmt_range(lv.start, lv.end))
            data = need_data()
            people = [lv.approver] + (data.notify if lv.status == APPROVED else [])
            if lv.email != ME.email:
                people.append(lv.email)
            notify(people, f"Leave cancelled: {lv.name}, {hr.fmt_range(lv.start, lv.end)}", hr.leave_details(lv, data.by_email.get(lv.email)),
                   "Leave cancelled", f"This leave was cancelled by {ME.name}.", accent="#6b7288")
            flash("Leave cancelled.")
        else:
            flash("This request has already changed.", ":material/info:")
        st.rerun()


def time_off_page():
    data = need_data()
    me, today = current_employee(data), hr.now_ist().date()
    top, action = st.columns([3, 1], vertical_alignment="center")
    with top:
        page_header("Time off", "Your balance, your requests and who is away.")
    if action.button("Apply for leave", type="primary", icon=":material/add:", width="stretch", disabled=bool(me.missing)):
        apply_leave()
    if me.missing:
        st.info(f"HR needs to add your {' and '.join(me.missing)} before you can apply for leave.")

    mine = sorted((lv for lv in data.leaves if lv.email == me.email), key=lambda lv: lv.start, reverse=True)
    summary, team, holidays = st.tabs(["My leave", "Who is away", "Holidays"])
    with summary:
        approved = [lv for lv in mine if lv.status == APPROVED and lv.start.year == today.year]
        items = []
        if me.type != hr.CONSULTANT:
            items.append(("Leave balance today", hr.fmt_days(data.balance(me, today))))
        else:
            items.append(("Comp-off balance", hr.fmt_days(data.comp_balance(me, today))))
        items += [(f"Paid leave booked in {today.year}", hr.fmt_days(sum(lv.paid for lv in approved))),
                  (f"LOP booked in {today.year}", hr.fmt_days(sum(lv.lop for lv in approved))),
                  ("Waiting for approval", hr.fmt_days(sum(lv.days for lv in mine if lv.status == PENDING)))]
        tiles(items)
        if me.type == hr.CONSULTANT:
            st.caption("Consultants do not have paid leave. Work approved on a weekend or holiday earns a compensatory day.")
            if st.button("Request a compensatory day", icon=":material/event_repeat:"):
                apply_comp_off()
        elif not me.missing:
            if me.on_probation(today):
                st.caption(f"You are on probation until {hr.fmt_date(me.confirmation)} and earn 1 leave a month. "
                           "The extra 0.5 for each of those months is added when you are confirmed.")
            with st.expander("How this balance was calculated"):
                entries = hr.leave_ledger(me, data.leaves, today, data.portal_start)
                if entries:
                    st.dataframe(pd.DataFrame([{"Date": hr.fmt_date(d), "Entry": label, "Change": f"{c:+g}", "Balance": b}
                                               for d, label, c, b in reversed(entries)]), hide_index=True, width="stretch")
                else:
                    st.caption("Your first leave is credited when you complete one month.")
        with card("requests"):
            heading("My requests")
            if not mine:
                st.html('<div class="empty">You have not applied for any leave yet.</div>')
            for lv in mine[:40]:
                c1, c2 = st.columns([5, 1], vertical_alignment="center")
                split = f"{hr.fmt_days(lv.paid)} paid, {hr.fmt_days(lv.lop)} LOP" if lv.lop else "Paid"
                note = f'<div class="d">Note: {escape(lv.decision_note)}</div>' if lv.decision_note else ""
                half = f", {lv.session.lower()}" if lv.session != "Full day" else ""
                c1.html(f'<div class="person"><div class="g"><div class="n">{hr.fmt_range(lv.start, lv.end)} '
                        f'&nbsp;{pill(lv.status, STATUS_TONE.get(lv.status, "muted"))}</div>'
                        f'<div class="d">{escape(lv.kind)}, {hr.days_text(lv.days)}{half}. {split}. {escape(lv.reason)}</div>{note}</div></div>')
                if lv.status == PENDING or (lv.status == APPROVED and lv.start > today):
                    if c2.button("Cancel", key=f"cancel_{lv.id}", width="stretch"):
                        cancel_leave(lv)
            comp = [r for r in data.raw[hr.COMP_REQUESTS] if r["Employee Email"] == me.email]
            if comp:
                heading("My compensatory work requests")
                st.html("".join(f'<div class="person"><div class="g"><div class="n">{hr.fmt_date(hr.parse_date(r["Work Date"]), True)} '
                                f'{pill(r["Status"], STATUS_TONE.get(r["Status"], "muted"))}</div><div class="d">{escape(r["Reason"])}</div></div></div>'
                                for r in comp[::-1][:20]))
    with team:
        upcoming = sorted((lv for lv in data.leaves if lv.status == APPROVED and lv.end >= today
                           and lv.start <= today + timedelta(days=30)), key=lambda lv: lv.start)
        with card("away"):
            heading("Approved leave in the next 30 days")
            st.html("".join(person(data.by_email.get(lv.email) or hr.Employee(lv.email, lv.name),
                                   hr.fmt_range(lv.start, lv.end), hr.days_text(lv.days), "info") for lv in upcoming)
                    or '<div class="empty">Nobody has approved leave in the next 30 days.</div>')
    with holidays:
        with card("holidays"):
            listed = sorted(data.holidays_for(me).items())
            st.dataframe(pd.DataFrame([{"Holiday": n, "Date": hr.fmt_date(d, True), "Status": "Past" if d < today else "Upcoming"}
                                       for d, n in listed]), hide_index=True, width="stretch")


# ============================================================
# ATTENDANCE
# ============================================================
def attendance_table(data, emp, days, today):
    lo, hi = 8 * 60, 21 * 60
    rows = ""
    for day in days:
        s = hr.day_status(emp, day, data.daily.get((emp.email, day)), data.leaves, data.holidays_for(emp), today)
        a, b = hr.parse_time(s.row.get("Check In")), hr.parse_time(s.row.get("Check Out"))
        now = hr.now_ist() if day == today else None
        bar = ""
        if a and (b or now):
            begin = a.hour * 60 + a.minute
            span = hr.span_minutes(s.row, now)
            x0, x1 = max(lo, min(hi, begin)), max(lo, min(hi, begin + span))
            bar = (f'<i class="{"late" if "Late in" in s.flags else ""}" style="left:{(x0 - lo) / (hi - lo) * 100:.1f}%;'
                   f'width:{max(1, (x1 - x0) / (hi - lo) * 100):.1f}%"></i>')
        hours = hr.fmt_minutes(hr.span_minutes(s.row, now)) if a and (b or now) else "—"
        rest = hr.break_minutes(s.row, now)
        flags = "".join(pill(f, "warn") for f in s.flags)
        rows += (f'<tr class="{"now" if day == today else ""}"><td><b>{day:%a}</b> {day:%d %b}</td><td>{hr.fmt_time(a)}</td>'
                 f'<td><div class="bar">{bar}</div></td><td>{hr.fmt_time(b)}</td><td>{hours}</td>'
                 f'<td>{hr.fmt_minutes(rest) if rest else "—"}</td>'
                 f'<td><span class="st t-{s.tone}">{escape(s.label or "—")}</span> {flags}</td></tr>')
    st.html('<div class="scroll"><table class="att"><tr><th>Day</th><th>In</th><th>8 AM to 9 PM</th><th>Out</th>'
            f'<th>Total</th><th>Break</th><th>Status</th></tr>{rows}</table></div>')


@st.dialog("Request an attendance correction")
def request_correction():
    data = need_data()
    me, now = current_employee(data), hr.now_ist()
    day = st.date_input("Attendance date", value=now.date(), max_value=now.date(), format="DD-MM-YYYY")
    row = data.daily.get((me.email, day), {})
    a, b = st.columns(2)
    start = a.time_input("Correct check-in", value=hr.parse_time(row.get("Check In")) or me.shift[0], key=f"cin_{day}", step=300)
    end = b.time_input("Correct check-out", value=hr.parse_time(row.get("Check Out")) or me.shift[1], key=f"cout_{day}", step=300)
    reason = st.text_area("Reason", placeholder="Explain why the attendance needs to be corrected.", max_chars=500)
    if st.button("Submit request", type="primary", width="stretch"):
        if not reason.strip():
            st.error("Please provide a reason for the correction.")
        elif end <= start:
            st.error("Check-out time must be later than check-in time.")
        elif any(r["Employee Email"] == me.email and hr.parse_date(r["Attendance Date"]) == day and r["Status"] == PENDING
                 for r in data.raw[hr.CORRECTIONS]):
            st.error("You already have a pending correction for this day.")
        else:
            get_store().append(hr.CORRECTIONS, {
                "Request ID": uuid.uuid4().hex[:12].upper(), "Employee Email": me.email, "Employee Name": me.name,
                "Attendance Date": day, "Requested Check In": start.strftime("%H:%M:%S"),
                "Requested Check Out": end.strftime("%H:%M:%S"), "Reason": reason.strip(), "Status": PENDING,
                "Approver Email": data.approver_for(me), "Submitted At": hr.stamp()})
            refresh()
            log_activity("Attendance correction requested", me.email, me.name, hr.fmt_date(day))
            notify([data.approver_for(me)], f"Attendance correction: {me.name}, {hr.fmt_date(day)}",
                   [("Employee", me.name), ("Date", hr.fmt_date(day, True)), ("Check-in", hr.fmt_time(start)),
                    ("Check-out", hr.fmt_time(end)), ("Reason", reason.strip())],
                   "Attendance correction", f"Your reportee {me.name} has asked for an attendance correction.", reply_to=me.email)
            flash("Correction request submitted.")
            st.rerun()


def attendance_page():
    data = need_data()
    me, now = current_employee(data), hr.now_ist()
    today = now.date()
    top, action = st.columns([3, 1], vertical_alignment="center")
    with top:
        page_header("Attendance", f"Your hours are {hr.fmt_time(me.shift[0])} to {hr.fmt_time(me.shift[1])}, "
                                  f"with {hr.GRACE_MINUTES} minutes of flexibility at check-in.")
    if action.button("Request a correction", icon=":material/edit_calendar:", width="stretch"):
        request_correction()

    row = data.daily.get((me.email, today), {})
    with card("punch"):
        c1, c2, c3 = st.columns([1.3, 1.2, 1.4], vertical_alignment="center")
        label, tone = hr.live_status(me, row, data.leaves, data.holidays_for(me), today)
        c1.html(f'<div class="hd">Today, {hr.fmt_date(today)}</div><div class="st t-{tone}">{escape(label)}'
                + (f' since {hr.fmt_time(hr.parse_time(row["Check In"]))}' if label == "In" else "") + "</div>")
        with c2:
            work_timer(row, now)
        with c3:
            attendance_buttons(row, "att")

    week, month = st.tabs(["Week", "Month"])
    with week:
        shift = st.session_state.setdefault("week_offset", 0)
        start = today - timedelta(days=(today.weekday() + 1) % 7) + timedelta(weeks=shift)
        a, b, c = st.columns([1, 4, 1], vertical_alignment="center")

        def move(step):
            st.session_state.week_offset += step
        a.button("Previous", icon=":material/chevron_left:", on_click=move, args=(-1,), width="stretch")
        b.html(f'<div style="text-align:center;font-weight:600">{hr.fmt_range(start, start + timedelta(days=6))}</div>')
        c.button("Next", icon=":material/chevron_right:", on_click=move, args=(1,), width="stretch", disabled=shift >= 0)
        with card("weektable"):
            attendance_table(data, me, [start + timedelta(days=i) for i in range(7)], today)
    with month:
        months = [hr.add_months(today.replace(day=1), -i) for i in range(12)]
        chosen = st.selectbox("Month", months, format_func=lambda d: f"{d:%B %Y}", key="my_month")
        r = (data.report([me], chosen.year, chosen.month, today) or [None])[0]
        if r:
            tiles([("Days present", hr.fmt_days(r["Present"])), ("Paid leave", hr.fmt_days(r["Paid Leave"])),
                   ("LOP and absent", hr.fmt_days(r["Total LOP"])), ("Late check-ins", r["Late In"]),
                   ("Missed check-outs", r["Missed Check-out"]), ("Hours worked", f'{r["Hours Worked"]:g}')])
        last = calendar.monthrange(chosen.year, chosen.month)[1]
        with card("monthtable"):
            attendance_table(data, me, [d for d in (chosen + timedelta(days=i) for i in range(last)) if d <= today][::-1], today)

    sent = [r for r in data.raw[hr.CORRECTIONS] if hr.norm_email(r["Employee Email"]) == me.email][::-1][:10]
    if sent:
        with card("corrections"):
            heading("My correction requests")
            st.html("".join(
                f'<div class="person"><div class="g"><div class="n">{hr.fmt_date(hr.parse_date(r["Attendance Date"]))} '
                f'{pill(r["Status"], STATUS_TONE.get(r["Status"], "muted"))}</div><div class="d">{escape(r["Requested Check In"][:5])} to '
                f'{escape(r["Requested Check Out"][:5])}. {escape(r["Reason"])}</div></div></div>' for r in sent))


# ============================================================
# APPROVALS
# ============================================================
def can_approve(data):
    return IS_HR or any(e.manager == ME.email for e in data.active) or bool(pending_items(data))


def pending_items(data):
    """Requests this person can decide. Nobody can approve their own."""
    found = []
    for tab in (hr.LEAVES, hr.CORRECTIONS, hr.COMP_REQUESTS):
        for r in data.raw[tab]:
            if str(r.get("Status", "")).strip().title() == PENDING and hr.norm_email(r["Employee Email"]) != ME.email and \
                    (IS_HR or hr.norm_email(r["Approver Email"]) == ME.email):
                found.append((tab, r))
    return found


def decide_leave(lv, approve, as_lop=False, waive=False):
    note = st.session_state.get(f"note_{lv.id}", "")
    store = get_store()
    refresh()
    data = need_data()  # recalculate with the latest balance
    emp = data.by_email.get(lv.email) or hr.Employee(lv.email, lv.name)
    change = {"Status": APPROVED if approve else REJECTED, "Decision By": ME.email, "Decided At": hr.stamp(),
              "Decision Note": note.strip()}
    if approve:
        if as_lop or (lv.auto_lop and not waive):
            lv.paid, lv.lop = 0.0, lv.days
        else:
            lv.paid, lv.lop = data.split(emp, lv.kind, lv.start, lv.days)
        change.update({"Paid Days": lv.paid, "LOP Days": lv.lop})
    done = store.update(hr.LEAVES, {"Request ID": lv.id, "Status": PENDING}, change)
    refresh()
    if not done:
        flash("This request was already decided or cancelled.", ":material/info:")
        return
    rows = hr.leave_details(lv, emp)
    if approve:
        rows += [("Paid days", hr.fmt_days(lv.paid)), ("LOP days", hr.fmt_days(lv.lop))]
    rows += [("Approved by" if approve else "Rejected by", ME.name), ("Note", note.strip())]
    when = hr.fmt_range(lv.start, lv.end)
    log_activity(f"Leave {'approved' if approve else 'rejected'}", lv.email, lv.name,
                 when + (f", {hr.fmt_days(lv.paid)} paid, {hr.fmt_days(lv.lop)} LOP" if approve else ""))
    if approve:
        ok = notify([lv.email], f"Your leave is approved: {when}", rows, "Leave approved",
                    f"Hi {lv.name}, your leave has been approved.", accent="#13804a")
        ok = notify([e for e in data.notify + [lv.approver] if e != lv.email],
                    f"{lv.name} is on leave for {hr.days_text(lv.days)}: {when}", rows, "Leave approved",
                    f"{lv.name} will be on leave for {hr.days_text(lv.days)}, {when}.", accent="#13804a") and ok
        flash(f"Approved. {lv.name} has been informed." if ok else "Approved.")
    else:
        notify([lv.email], f"Your leave request was not approved: {when}", rows, "Leave rejected",
               f"Hi {lv.name}, your leave request was not approved. Please speak to your reporting manager if you have questions.",
               accent="#c4314b", reply_to=ME.email)
        flash("Request rejected.")


def decide_correction(r, approve):
    store, day = get_store(), hr.parse_date(r["Attendance Date"])
    done = store.update(hr.CORRECTIONS, {"Request ID": r["Request ID"], "Status": PENDING}, {
        "Status": APPROVED if approve else REJECTED, "Decided At": hr.stamp(),
        "Decision": f'{"Approved" if approve else "Rejected"} by {ME.email}'})
    if done and approve:
        match = {"Employee Email": r["Employee Email"], "Date": day.isoformat()}
        entry = {"Check In": r["Requested Check In"], "Check Out": r["Requested Check Out"], "Status": "Corrected",
                 "Last Updated": hr.now_ist().strftime("%H:%M:%S")}
        if not store.update(hr.DAILY, match, entry):
            store.append(hr.DAILY, {**match, "Employee Name": r["Employee Name"], **entry})
    finish_decision(done, approve, r, "Attendance correction", hr.fmt_date(day))


def decide_comp_off(r, approve):
    done = get_store().update(hr.COMP_REQUESTS, {"Request ID": r["Request ID"], "Status": PENDING}, {
        "Status": APPROVED if approve else REJECTED, "Decision By": ME.email, "Decided At": hr.stamp()})
    finish_decision(done, approve, r, "Compensatory work request", hr.fmt_date(hr.parse_date(r["Work Date"])))


def finish_decision(done, approve, r, what, when):
    refresh()
    if not done:
        flash("This request was already decided.", ":material/info:")
        return
    word = "approved" if approve else "rejected"
    log_activity(f"{what} {word}", hr.norm_email(r["Employee Email"]), r["Employee Name"], when)
    notify([hr.norm_email(r["Employee Email"])], f"{what} {word}: {when}",
           [("Date", when), ("Reason given", r["Reason"]), ("Decided by", ME.name)], what,
           f'Hi {r["Employee Name"]}, your request was {word}.', accent="#13804a" if approve else "#c4314b")
    flash(f"Request {word}.")


def approvals_page():
    data = need_data()
    page_header("Approvals", "All pending requests in the company." if IS_HR else "Requests from people who report to you.")
    items = pending_items(data)
    today = hr.now_ist().date()
    if not items:
        st.html('<div class="panel empty" style="padding:26px 20px">All set. No requests are waiting for approval.</div>')
    for tab, r in items:
        rid = r["Request ID"]
        with card(f"req_{rid}"):
            emp = data.by_email.get(hr.norm_email(r["Employee Email"])) or hr.Employee(r["Employee Email"], r["Employee Name"])
            if tab == hr.LEAVES:
                lv = hr.leave_from_row(r)
                if lv is None:
                    st.warning(f"Leave request {rid} has unreadable dates in the Google Sheet.")
                    continue
                paid, lop = (0.0, lv.days) if lv.auto_lop else data.split(emp, lv.kind, lv.start, lv.days)
                st.html(person(emp, f'{escape(emp.designation or emp.department)}', "Leave request", "info"))
                half = f" ({lv.session.lower()})" if lv.session != "Full day" else ""
                facts = [("Dates", hr.fmt_range(lv.start, lv.end)), ("Days", hr.fmt_days(lv.days) + half),
                         ("Type", f"{lv.kind}, {lv.applied_as.lower()}"), ("Submitted", lv.submitted[:16])]
                if lv.kind == CASUAL:
                    facts.append(("Balance on that date", hr.fmt_days(data.balance(emp, lv.start))))
                facts += [("If approved", f"{hr.fmt_days(paid)} paid, {hr.fmt_days(lop)} LOP"), ("Reason", lv.reason)]
                st.html('<div class="kv">' + "".join(f"<div><span>{l}</span><b>{escape(v)}</b></div>" for l, v in facts) + "</div>")
                if lv.notes:
                    st.warning(lv.notes)
                same = [o for o in data.leaves if o.status == APPROVED and o.email != lv.email and o.start <= lv.end and lv.start <= o.end
                        and emp.department and (data.by_email.get(o.email) or emp).department == emp.department and o.email in data.by_email]
                if same:
                    st.caption("Also away from this team: " + ", ".join(sorted({o.name for o in same})))
                if lv.document.startswith("https://"):
                    st.link_button("Open supporting document", lv.document, icon=":material/attach_file:")
                st.text_input("Note to employee (optional)", key=f"note_{rid}", max_chars=300)
                waive = lv.auto_lop and st.checkbox("Genuine medical emergency: use the leave balance instead of LOP", key=f"waive_{rid}")
                a, b, c = st.columns(3)
                a.button("Approve", type="primary", key=f"ok_{rid}", width="stretch", on_click=decide_leave,
                         args=(lv, True), kwargs={"waive": waive})
                if paid or waive:
                    b.button("Approve as LOP", key=f"lop_{rid}", width="stretch", on_click=decide_leave,
                             args=(lv, True), kwargs={"as_lop": True})
                c.button("Reject", key=f"no_{rid}", width="stretch", on_click=decide_leave, args=(lv, False))
            else:
                correction = tab == hr.CORRECTIONS
                st.html(person(emp, escape(emp.designation or emp.department),
                               "Attendance correction" if correction else "Compensatory work", "info"))
                if correction:
                    day = hr.parse_date(r["Attendance Date"])
                    now_row = data.daily.get((emp.email, day), {})
                    facts = [("Date", hr.fmt_date(day, True)),
                             ("Recorded", f'{hr.fmt_time(hr.parse_time(now_row.get("Check In")))} to {hr.fmt_time(hr.parse_time(now_row.get("Check Out")))}'),
                             ("Requested", f'{hr.fmt_time(hr.parse_time(r["Requested Check In"]))} to {hr.fmt_time(hr.parse_time(r["Requested Check Out"]))}')]
                else:
                    day = hr.parse_date(r["Work Date"])
                    facts = [("Work date", hr.fmt_date(day, True)),
                             ("Check-in that day", "Yes" if data.daily.get((emp.email, day), {}).get("Check In") else
                              ("Not yet" if day and day >= today else "None recorded"))]
                facts.append(("Reason", r["Reason"]))
                st.html('<div class="kv">' + "".join(f"<div><span>{l}</span><b>{escape(v)}</b></div>" for l, v in facts) + "</div>")
                decide = decide_correction if correction else decide_comp_off
                a, b, _ = st.columns(3)
                a.button("Approve", type="primary", key=f"ok_{rid}", width="stretch", on_click=decide, args=(r, True))
                b.button("Reject", key=f"no_{rid}", width="stretch", on_click=decide, args=(r, False))

    team = {e.email for e in data.active if e.manager == ME.email}
    booked = sorted((lv for lv in data.leaves if lv.status == APPROVED and lv.end >= today and
                     (IS_HR or lv.email in team)), key=lambda lv: lv.start)
    if booked:
        with card("booked"):
            heading("Approved leave, current and upcoming")
            for lv in booked:
                a, b = st.columns([5, 1], vertical_alignment="center")
                a.html(person(data.by_email.get(lv.email) or hr.Employee(lv.email, lv.name),
                              f"{hr.fmt_range(lv.start, lv.end)}, {hr.days_text(lv.days)} ({hr.fmt_days(lv.paid)} paid, {hr.fmt_days(lv.lop)} LOP)"))
                if IS_HR and b.button("Cancel", key=f"hrcancel_{lv.id}", width="stretch"):
                    cancel_leave(lv)


# ============================================================
# TEAM
# ============================================================
def team_page():
    data = need_data()
    today = hr.now_ist().date()
    page_header("Team", "Who is in, on a break or on leave right now.")
    status = {e.email: hr.live_status(e, data.daily.get((e.email, today)), data.leaves, data.holidays_for(e), today) for e in data.active}
    counts = lambda *names: sum(s[0] in names for s in status.values())
    tiles([("People", len(data.active)), ("In", counts("In")), ("On a break", counts("Break")),
           ("On leave", counts("Leave", "Half-day leave")), ("Yet to check in", counts("Yet to check in"))])
    a, b = st.columns([1, 2])
    team = a.selectbox("Department", ["All departments"] + sorted({e.department for e in data.active if e.department}))
    search = b.text_input("Search", placeholder="Name, role or employee ID").strip().lower()
    shown = [e for e in data.active if (team == "All departments" or e.department == team)
             and search in f"{e.name} {e.designation} {e.emp_id}".lower()]
    if not shown:
        st.html('<div class="panel empty">No one matches. HR adds people on the Employees page.</div>')
    html = ""
    for e in shown:
        lines = [x for x in (e.designation, e.department, e.email, e.phone) if x]
        html += person(e, "<br>".join(map(escape, lines)), *status[e.email])
    st.html(f'<div class="grid">{html}</div>')


# ============================================================
# ANNOUNCEMENTS
# ============================================================
def announcement_ready(ready):
    if not ready:
        st.error("Please enter a title and a message.")
    return ready


def announcements_page():
    data = need_data()
    page_header("Announcements", "Company news and notices.")
    if IS_HR:
        with card("compose"):
            heading("New announcement", f"It appears on everyone's home page and is emailed to {len(data.team_emails())} active employees.")
            version = st.session_state.setdefault("ann_version", 0)
            a, b = st.columns([3, 1])
            title = a.text_input("Title", key=f"ann_title_{version}", max_chars=120)
            category = b.selectbox("Category", ["General", "Important", "Event", "Policy update"], key=f"ann_cat_{version}")
            message = st.text_area("Message", height=170, key=f"ann_msg_{version}", placeholder="Write the notice here. Leave a blank line between paragraphs.")
            ready = bool(title.strip() and message.strip())
            subject, text, html = hr.announcement_email(title.strip(), category, message.strip(), ME.name, portal_button())
            if ready:
                with st.expander("Preview the email"):
                    st.html(html)
            x, y = st.columns(2)
            if x.button("Send a test to me", width="stretch") and announcement_ready(ready):
                try:
                    sent, failed = get_mailer().send_to_each([ME.email], subject, text, html)
                    st.success(f"Test sent to {ME.email}.") if sent else st.error(failed[0][1])
                except Exception as exc:
                    st.error(f"The test could not be sent: {exc}")
            if y.button("Publish and email everyone", type="primary", width="stretch") and announcement_ready(ready):
                publish_announcement(title.strip(), category, message.strip(), subject, text, html)
    posts = data.raw[hr.ANNOUNCEMENTS][::-1]
    st.html('<div class="panel">' + ("".join(announcement_html(p) for p in posts) or '<div class="empty">No announcements yet.</div>') + "</div>")


@st.dialog("Publish this announcement?")
def publish_announcement(title, category, message, subject, text, html):
    people = need_data().team_emails()
    st.write(f"**{title}** will be emailed to {len(people)} people.")
    if not people:
        st.warning("The employee directory is empty, so nobody would get the email.")
    if st.button("Publish and send", type="primary", width="stretch"):
        store, ann_id = get_store(), hr.new_id("ANN")
        store.append(hr.ANNOUNCEMENTS, {"Announcement ID": ann_id, "Title": title, "Category": category, "Message": message,
                                        "Posted By": ME.name, "Posted At": hr.stamp(), "Emailed To": "Sending"})
        with st.spinner("Sending emails..."):
            try:
                sent, failed = get_mailer().send_to_each(people, subject, text, html)
                result = f"{sent} of {len(people)}" + (": failed for " + ", ".join(f[0] for f in failed) if failed else "")
                flash(f"Published and emailed to {result}.", ":material/warning:" if failed else ":material/check_circle:")
            except Exception as exc:
                result = f"Not sent: {exc}"
                flash(f"Published on the portal, but the email was not sent: {exc}", ":material/warning:")
        store.update(hr.ANNOUNCEMENTS, {"Announcement ID": ann_id}, {"Emailed To": result})
        log_activity("Announcement published", details=title)
        refresh()
        st.session_state.ann_version += 1
        st.rerun()


# ============================================================
# EMPLOYEE RECORDS
# ============================================================
DATE_COLUMNS = ["Date of Joining", "Date of Birth", "Confirmation Date", "Opening Balance Date", "Variable Due From",
                "Last Working Day"]
BIRTH_HELP = f"The year {hr.UNKNOWN_YEAR} means only the day and month are known."


def shown(column, value):
    """A stored value the way people read it."""
    if column == "Date of Birth":
        return hr.fmt_birthday(hr.parse_date(value))
    if column in DATE_COLUMNS:
        return hr.fmt_date(hr.parse_date(value)) if value else "—"
    if column == "Manager Email":
        found = need_data().by_email.get(hr.norm_email(value))
        return found.name if found else value or "—"
    return str(value) if value not in (None, "") else "—"


def record_changes(old, new):
    """[(column, old value, new value)] for the columns that really changed."""
    found = []
    for column, value in new.items():
        before, after = str(old.get(column, "")).strip(), str(hr._plain(value)).strip()
        if column in DATE_COLUMNS:
            same = hr.parse_date(before) == hr.parse_date(after)
        elif hr.to_float(before, None) is not None and hr.to_float(after, None) is not None:
            same = hr.to_float(before) == hr.to_float(after)
        else:
            same = before == after
        if not same:
            found.append((column, before, after))
    return found


def directory_row(data, email):
    return next((r for r in data.raw[hr.DIRECTORY] if hr.norm_email(r["Employee Email"]) == email), {})


def save_employees(rows, message, action="Details updated", tell=False):
    """Save directory rows, log what changed, and optionally email each person."""
    data = need_data()
    old = {r["Employee Email"]: directory_row(data, r["Employee Email"]) for r in rows}
    get_store().upsert(hr.DIRECTORY, "Employee Email", rows)
    refresh()
    log, emails = [], []
    for r in rows:
        email, before = r["Employee Email"], old[r["Employee Email"]]
        name = r.get("Employee Name") or before.get("Employee Name") or email
        changes = record_changes(before, r)
        if not changes:
            continue
        added = not before
        text = "Added to the directory" if added else "; ".join(f"{c}: {shown(c, a)} to {shown(c, b)}" for c, a, b in changes)
        log.append({"Time": hr.stamp(), "Done By": ME.name, "Action": "Employee added" if added else action,
                    "Employee Email": email, "Employee Name": name, "Details": text[:1000]})
        public = [(c, shown(c, b)) for c, a, b in changes if c not in hr.PRIVATE_COLUMNS and c not in ("Active", "Last Working Day")]
        if tell and public and not added:
            emails.append((email, name, public))
    try:
        get_store().append_many(hr.ACTIVITY, log)
    except Exception as exc:
        print(f"Activity log failed: {exc}")
    for email, name, public in emails:
        notify([email], "Your employee details were updated", public, "Employee details",
               f"Hi {name}, HR has updated these details in your employee record. If anything is wrong, reply to this email.",
               reply_to=ME.email)
    flash(message)
    return len(log)


# ============================================================
# MY PROFILE
# ============================================================
def details_html(rows):
    return '<div class="kv">' + "".join(f"<div><span>{escape(l)}</span><b>{escape(str(v or '—'))}</b></div>" for l, v in rows) + "</div>"


def job_details(data, e, private=False):
    manager = data.by_email.get(e.manager)
    today = hr.now_ist().date()
    rows = [("Employee ID", e.emp_id), ("Work email", e.email), ("Department", e.department), ("Designation", e.designation),
            ("Employment type", e.type + (" (on probation)" if e.on_probation(today) else "")), ("Reporting manager", manager.name if manager else e.manager),
            ("Date of joining", hr.fmt_date(e.joined)), ("Work hours", f"{hr.fmt_time(e.shift[0])} to {hr.fmt_time(e.shift[1])}")]
    if e.type == hr.FULL_TIME and e.joined:
        rows.append(("Confirmation date", hr.fmt_date(e.confirmation)))
    if e.last_day:
        rows.append(("Last working day", hr.fmt_date(e.last_day)))
    if private:
        amount = f"₹{e.variable_amount:,.0f}" if e.variable_amount is not None else "Amount not set"
        rows.append(("Variable pay", f"{e.variable}, {amount}" if e.variable else hr.NO_VARIABLE))
    return rows


def personal_details(row):
    return [(c, shown(c, row.get(c, ""))) for c in hr.SELF_SERVICE]


def profile_page():
    data = need_data()
    me = current_employee(data)
    page_header("My profile", "Keep your contact details up to date. HR is told about every change.")
    row = directory_row(data, me.email)
    if not row:
        st.info("You are not in the employee directory yet. Please ask HR to add you.")
        return
    a, b = st.columns([1.5, 1], gap="medium")
    with a, card("personal"):
        heading("Personal details", "You can change these yourself.")
        with st.form("profile_form", border=False):
            x, y = st.columns(2)
            known = me.born if me.born and me.born.year != hr.UNKNOWN_YEAR else None
            new = {"Phone": x.text_input("Phone", row["Phone"], max_chars=20),
                   "Personal Email": y.text_input("Personal email", row["Personal Email"], max_chars=120)}
            new["Date of Birth"] = x.date_input("Date of birth", known, format="DD-MM-YYYY", min_value=date(1940, 1, 1),
                                                max_value=hr.now_ist().date())
            groups = ["", "A+", "A-", "B+", "B-", "AB+", "AB-", "O+", "O-"]
            new["Blood Group"] = y.selectbox("Blood group", groups, index=groups.index(row["Blood Group"]) if row["Blood Group"] in groups else 0,
                                             format_func=lambda g: g or "Not given")
            new["Emergency Contact"] = x.text_input("Emergency contact name", row["Emergency Contact"], max_chars=80)
            new["Emergency Phone"] = y.text_input("Emergency contact phone", row["Emergency Phone"], max_chars=20)
            new["Address"] = st.text_area("Current address", row["Address"], max_chars=400)
            if me.born and not known:
                st.caption(f"HR has your birthday as {hr.fmt_birthday(me.born)}, without the year. Choose the full date to complete it.")
            if st.form_submit_button("Save my details", type="primary", width="stretch"):
                new = {k: v.strip() if isinstance(v, str) else v for k, v in new.items()}
                if new["Date of Birth"] is None:
                    del new["Date of Birth"]
                elif hr.clean_birth_date(new["Date of Birth"]).year == hr.UNKNOWN_YEAR:
                    st.error("Please check the year in your date of birth.")
                    st.stop()
                changes = record_changes(row, new)
                if new["Personal Email"] and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", new["Personal Email"]):
                    st.error("Please check your personal email address.")
                elif not changes:
                    st.info("There are no changes to save.")
                else:
                    save_employees([{"Employee Email": me.email, **{c: new[c] for c, _, _ in changes}}],
                                   "Your details are saved.", action="Updated own profile")
                    notify([HR_EMAIL], f"{me.name} updated their profile", [(c, f"{shown(c, old)} → {shown(c, now)}") for c, old, now in changes],
                           "Profile update", f"{me.name} changed these details in the portal. Nothing is needed from you.", reply_to=me.email)
                    st.rerun()
    with b:
        with card("job"):
            heading("Job details", "Only HR can change these.")
            st.html(details_html(job_details(data, me)))
        with card("askhr"):
            heading("Something wrong?")
            version = st.session_state.setdefault("ask_version", 0)
            text = st.text_area("Tell HR what to correct", key=f"ask_{version}", max_chars=500, placeholder="For example, my designation is out of date.")
            if st.button("Send to HR", width="stretch"):
                if not text.strip():
                    st.error("Please write what needs to be corrected.")
                elif notify([HR_EMAIL], f"Profile correction request: {me.name}", [("Employee", me.name), ("Request", text.strip())],
                            "Profile correction", f"{me.name} has asked HR to correct their job details.", reply_to=me.email):
                    log_activity("Profile correction requested", me.email, me.name, text.strip())
                    flash("Sent to HR.")
                    st.session_state.ask_version += 1
                    st.rerun()
                else:
                    show_flash()


# ============================================================
# HR AND MANAGEMENT: EMPLOYEES
# ============================================================
def staff_only(hr_only=False):
    if not (IS_HR or (IS_VIEWER and not hr_only)):
        st.stop()


@st.dialog("Employee details", width="large")
def edit_employee(email=None):
    staff_only(hr_only=True)
    data = need_data()
    emp = data.by_email.get(email) or hr.Employee("", "")
    row = directory_row(data, email) if email else {}
    today = hr.now_ist().date()
    dates = {"format": "DD-MM-YYYY", "min_value": date(1900, 1, 1), "max_value": today + timedelta(days=730)}
    with st.form("employee_form", border=False):
        job, pay, personal = st.tabs(["Job", "Leave and variable pay", "Personal"])
        with job:
            a, b, c = st.columns(3)
            name = a.text_input("Full name *", emp.name)
            address = b.text_input("Work email *", emp.email, disabled=bool(email))
            emp_id = c.text_input("Employee ID", emp.emp_id)
            teams = hr.DEPARTMENTS + sorted({e.department for e in data.employees if e.department} - set(hr.DEPARTMENTS))
            team = a.selectbox("Department", teams, index=teams.index(emp.department) if emp.department in teams else None)
            role = b.text_input("Designation", emp.designation)
            kind = c.selectbox("Employment type *", hr.EMPLOYMENT_TYPES,
                               index=hr.EMPLOYMENT_TYPES.index(emp.type) if emp.type else None)
            joined = a.date_input("Date of joining *", emp.joined, **dates)
            managers = [""] + [e.email for e in data.active if e.email != email]
            if emp.manager and emp.manager not in managers:
                managers.append(emp.manager)
            manager = b.selectbox("Reporting manager", managers, index=managers.index(emp.manager) if emp.manager in managers else 0,
                                  format_func=lambda m: (data.by_email[m].name if m in data.by_email else m) if m else "None (requests go to HR)")
            confirmed = c.date_input("Confirmation date", emp.confirmed_on, **dates,
                                     help="Leave empty to use 3 months after joining. Set a later date if probation is extended.")
            listed = str(row.get("Active", "Yes")).strip().lower() not in ("no", "false", "inactive", "0")
            active = a.selectbox("Status", ["Active", "Left the company"], index=0 if listed else 1)
        with pay:
            a, b = st.columns(2)
            opening = a.number_input("Opening leave balance", value=emp.opening, step=0.5, min_value=0.0, max_value=100.0,
                                     help="Balance to start from, for example the current balance in Zoho People.")
            opening_date = b.date_input("Balance as of the start of", emp.opening_date, **dates,
                                        help="Credits and leave from this date onwards are counted by the portal.")
            cycles = [hr.NO_VARIABLE] + list(hr.VARIABLE_CYCLES)
            cycle = a.selectbox("Variable pay", cycles, index=cycles.index(emp.variable) if emp.variable else 0)
            amount = b.number_input("Variable amount each time (₹)", value=emp.variable_amount, step=500.0, min_value=0.0,
                                    help="Only HR and management can see this. It is never emailed to the employee.")
            variable_from = a.date_input("Count variable pay from", emp.variable_from, **dates,
                                         help="Leave empty to count from the joining date. A half-yearly amount is due 6 months after this date, then every 6 months.")
        with personal:
            a, b, c = st.columns(3)
            born = a.date_input("Date of birth", emp.born, **dates, help=BIRTH_HELP)
            values = {}
            for box, column, label in ((b, "Phone", "Phone"), (c, "Personal Email", "Personal email"), (a, "Blood Group", "Blood group"),
                                       (b, "Emergency Contact", "Emergency contact name"), (c, "Emergency Phone", "Emergency contact phone")):
                values[column] = box.text_input(label, row.get(column, "")).strip()
            values["Address"] = st.text_area("Address", row.get("Address", "")).strip()
        if email:
            tell = st.checkbox("Email the employee what changed (variable pay is never included)", value=True)
            onboard = False
        else:
            tell = False
            onboard = st.checkbox("Start onboarding: create the checklist, welcome the employee and inform the manager by email", value=True)
        saved = st.form_submit_button("Save" if email else "Add employee", type="primary", width="stretch")
    if saved:
        address = hr.norm_email(email or address)
        if not name.strip() or not kind or not joined:
            st.error("Name, employment type and date of joining are required.")
        elif not hr.is_company_email(address):
            st.error(f"Use a {COMPANY_DOMAIN} email address.")
        elif not email and address in data.by_email:
            st.error("This person is already in the directory.")
        elif (opening is None) != (opening_date is None):
            st.error("Enter both the opening balance and its date, or leave both empty.")
        else:
            if emp.type and kind != emp.type and not emp.missing and (opening, opening_date) == (emp.opening, emp.opening_date):
                # Keep what was earned so far; the new monthly rate applies from tomorrow.
                opening, opening_date = data.balance(emp, today), today + timedelta(days=1)
            new = {"Employee Email": address, "Employee Name": name.strip(), "Manager Email": manager,
                   "Active": "Yes" if active == "Active" else "No", "Employee ID": emp_id.strip(), "Department": team or "",
                   "Designation": role.strip(), "Employment Type": kind, "Date of Joining": joined, "Date of Birth": born,
                   "Confirmation Date": confirmed, "Opening Leave Balance": opening, "Opening Balance Date": opening_date,
                   "Variable Cycle": cycle, "Variable Amount": amount, "Variable Due From": variable_from, **values}
            if active == "Active" and emp.last_day and emp.last_day < today:
                new["Last Working Day"] = ""  # someone who came back
            if email and not row.get("Variable Cycle") and cycle == hr.NO_VARIABLE:
                del new["Variable Cycle"]
            save_employees([new], f"{name.strip()} saved.", tell=tell)
            if onboard:
                start_process("Onboarding", need_data().by_email[address], joined)
            st.rerun()


def start_process(process, emp, base, tell_employee=True):
    """Create an onboarding or exit checklist and email the people who have tasks."""
    get_store().append_many(hr.TASKS, hr.checklist_rows(process, emp, base))
    refresh()
    log_activity(f"{process} started", emp.email, emp.name, hr.fmt_date(base))
    data = need_data()
    manager = data.approver_for(emp)
    lines = lambda owner: ". ".join(t for t, o, _ in hr.CHECKLISTS[process] if o == owner)
    manager_name = data.by_email[manager].name if manager in data.by_email else manager
    facts = [("Employee", emp.name), ("Designation", emp.designation), ("Department", emp.department), ("Reporting manager", manager_name)]
    others = [p for p in [manager, *data.notify] if p != emp.email]
    if process == "Onboarding":
        personal = directory_row(data, emp.email).get("Personal Email", "")
        notify([emp.email, personal], f"Welcome to Germane Media, {emp.name}!",
               [("Joining date", hr.fmt_date(base, True)), ("Work hours", f"{hr.fmt_time(emp.shift[0])} to {hr.fmt_time(emp.shift[1])}"),
                ("Reporting manager", manager_name), ("Your work email", emp.email), ("Your first tasks", lines("Employee"))],
               "Welcome", f"Hi {emp.name}, we are happy to have you with us. Sign in to the HR Portal with your work Google account "
               "to check in, apply for leave, read the policies and complete your profile.", accent="#13804a", reply_to=HR_EMAIL)
        notify(others, f"New joiner: {emp.name}, {hr.fmt_date(base)}", facts + [("Joining date", hr.fmt_date(base, True)), ("Manager tasks", lines("Manager"))],
               "New joiner", f"{emp.name} is joining Germane Media. Tasks for the manager are on the portal home page.")
    else:
        if tell_employee:
            notify([emp.email], f"Your last working day is {hr.fmt_date(base)}", [("Last working day", hr.fmt_date(base, True)),
                   ("Your tasks", lines("Employee")), ("Final settlement", f"Processed after your last working day, by {hr.fmt_date(base + timedelta(days=30))}")],
                   "Exit process", f"Hi {emp.name}, please hand over your work and company assets to {manager_name} before your last working day.", reply_to=HR_EMAIL)
        notify(others, f"{emp.name}'s last working day is {hr.fmt_date(base)}", facts + [("Last working day", hr.fmt_date(base, True)), ("Manager tasks", lines("Manager"))],
               "Exit process", f"The exit process for {emp.name} has started. Tasks for the manager are on the portal home page.")


@st.dialog("Start the exit process")
def start_exit(email):
    staff_only(hr_only=True)
    data = need_data()
    emp, today = data.by_email[email], hr.now_ist().date()
    day = st.date_input("Last working day", emp.last_day or today + timedelta(days=30), format="DD-MM-YYYY")
    tell = st.checkbox(f"Email {emp.name} about the last working day and handover", value=True)
    st.caption("Portal access ends after this day. Their manager and the people who get leave notifications are informed by email.")
    if st.button("Start exit", type="primary", width="stretch"):
        save_employees([{"Employee Email": email, "Last Working Day": day}], f"Exit started for {emp.name}.", action="Last working day set")
        if not any(r["Process"] == "Exit" and hr.norm_email(r["Employee Email"]) == email and r["Status"] == PENDING for r in data.raw[hr.TASKS]):
            start_process("Exit", emp, day, tell)
        st.rerun()


@st.dialog("Add leave for this employee")
def add_leave(email):
    staff_only(hr_only=True)
    data = need_data()
    emp, today = data.by_email[email], hr.now_ist().date()
    st.caption("Use this when someone could not apply themselves. It is saved as approved.")
    kind = st.selectbox("Leave type", [CASUAL, COMP_OFF], index=1 if emp.type == hr.CONSULTANT else 0)
    a, b = st.columns(2)
    start = a.date_input("From", today, format="DD-MM-YYYY")
    end = b.date_input("To", start, format="DD-MM-YYYY", min_value=start, key=f"hr_to_{start}")
    session = "Full day"
    if start == end:
        session = st.segmented_control("Session", ["Full day", "First half", "Second half"], default="Full day") or "Full day"
    lop_only = st.checkbox("Leave without pay (LOP)")
    reason = st.text_input("Reason", max_chars=500)
    days = hr.count_leave_days(start, end, session, data.holidays_for(emp))
    paid, lop = (0.0, days) if lop_only else data.split(emp, kind, start, days)
    st.write(f"{hr.days_text(days)}: {hr.fmt_days(paid)} paid, {hr.fmt_days(lop)} LOP.")
    if st.button("Save leave", type="primary", width="stretch"):
        if days <= 0:
            st.error("The dates you chose are all weekends or holidays.")
        elif hr.overlapping(data.leaves, email, start, end):
            st.error("There is already a leave request for these dates.")
        elif emp.missing:
            st.error(f"Add the {' and '.join(emp.missing)} first.")
        else:
            entry = {"Request ID": hr.new_id("LV"), "Employee Email": email, "Employee Name": emp.name, "Leave Type": kind,
                     "Applied As": hr.PLANNED, "From": start, "To": end, "Session": session, "Days": days,
                     "Reason": reason.strip() or "Added by HR", "Status": APPROVED, "Approver Email": ME.email,
                     "Submitted At": hr.stamp(), "Decision By": ME.email, "Decided At": hr.stamp(),
                     "Policy Notes": "Added by HR.", "Paid Days": paid, "LOP Days": lop}
            get_store().append(hr.LEAVES, entry)
            refresh()
            when = hr.fmt_range(start, end)
            log_activity("Leave added by HR", email, emp.name, f"{when}, {hr.fmt_days(paid)} paid, {hr.fmt_days(lop)} LOP")
            rows = hr.leave_details(hr.leave_from_row({k: str(hr._plain(v)) for k, v in entry.items()}), emp) + \
                [("Paid days", hr.fmt_days(paid)), ("LOP days", hr.fmt_days(lop))]
            notify([email], f"Leave added for you: {when}", rows, "Leave approved", f"Hi {emp.name}, HR has recorded this leave for you.", accent="#13804a")
            notify([p for p in dict.fromkeys(data.notify + [data.approver_for(emp)]) if p != email],
                   f"{emp.name} is on leave for {hr.days_text(days)}: {when}", rows, "Leave approved",
                   f"{emp.name} will be on leave for {hr.days_text(days)}, {when}.", accent="#13804a")
            flash("Leave added.")
            st.rerun()


@st.dialog("Correct attendance")
def fix_attendance(email):
    staff_only(hr_only=True)
    data = need_data()
    emp, today = data.by_email[email], hr.now_ist().date()
    day = st.date_input("Date", today, max_value=today, format="DD-MM-YYYY")
    row = data.daily.get((email, day), {})
    a, b = st.columns(2)
    start = a.time_input("Check-in", hr.parse_time(row.get("Check In")) or emp.shift[0], key=f"fix_in_{day}", step=300)
    end = b.time_input("Check-out", hr.parse_time(row.get("Check Out")), key=f"fix_out_{day}", step=300)
    if st.button("Save attendance", type="primary", width="stretch"):
        if end and end <= start:
            st.error("Check-out time must be later than check-in time.")
            return
        match = {"Employee Email": email, "Date": day.isoformat()}
        entry = {"Check In": start.strftime("%H:%M:%S"), "Check Out": end.strftime("%H:%M:%S") if end else "",
                 "Status": "Corrected", "Last Updated": hr.now_ist().strftime("%H:%M:%S")}
        if not get_store().update(hr.DAILY, match, entry):
            get_store().append(hr.DAILY, {**match, "Employee Name": emp.name, **entry})
        refresh()
        times = f"{hr.fmt_time(start)} to {hr.fmt_time(end)}"
        log_activity("Attendance corrected by HR", email, emp.name, f"{hr.fmt_date(day)}: {times}")
        notify([email], f"Your attendance was corrected: {hr.fmt_date(day)}", [("Date", hr.fmt_date(day, True)), ("Check-in", hr.fmt_time(start)),
               ("Check-out", hr.fmt_time(end))], "Attendance", f"Hi {emp.name}, HR has corrected your attendance.", reply_to=ME.email)
        flash("Attendance saved.")
        st.rerun()
    if row:
        st.divider()
        st.caption(f"Recorded for {hr.fmt_date(day)}: {hr.fmt_time(hr.parse_time(row.get('Check In')))} to "
                   f"{hr.fmt_time(hr.parse_time(row.get('Check Out')))}. Deleting it lets {emp.name} check in again if it is today.")
        if st.button("Delete this entry", icon=":material/delete:", width="stretch"):
            get_store().delete(hr.DAILY, {"Employee Email": email, "Date": day.isoformat()})
            refresh()
            log_activity("Attendance entry deleted by HR", email, emp.name,
                         f"{hr.fmt_date(day)}: {row.get('Check In') or '—'} to {row.get('Check Out') or '—'}")
            if email != ME.email:
                notify([email], f"Your attendance entry was deleted: {hr.fmt_date(day)}", [("Date", hr.fmt_date(day, True))], "Attendance",
                       f"Hi {emp.name}, HR has deleted your attendance entry for this day.", reply_to=ME.email)
            flash("Attendance entry deleted.")
            st.rerun()


def activity_table(rows, person_column=True):
    if not rows:
        st.html('<div class="empty">No activity yet.</div>')
        return
    columns = ["Time", "Done By", "Action"] + (["Employee Name"] if person_column else []) + ["Details"]
    st.dataframe(pd.DataFrame(rows)[columns].rename(columns={"Employee Name": "Employee"}), hide_index=True, width="stretch",
                 column_config={"Details": st.column_config.TextColumn(width="large")})


def employee_detail(data, email):
    e, today = data.by_email[email], hr.now_ist().date()
    row = directory_row(data, email)
    with card("employee"):
        label, tone = hr.live_status(e, data.daily.get((email, today)), data.leaves, data.holidays_for(e), today) if e.active else ("Left", "muted")
        st.html(person(e, escape(e.designation or e.department), label, tone))
        if IS_HR:
            a, b, c, d = st.columns(4)
            if a.button("Edit details", type="primary", icon=":material/edit:", width="stretch"):
                edit_employee(email)
            if b.button("Add leave", icon=":material/beach_access:", width="stretch"):
                add_leave(email)
            if c.button("Correct attendance", icon=":material/schedule:", width="stretch"):
                fix_attendance(email)
            if d.button("Start exit", icon=":material/logout:", width="stretch", disabled=not e.active):
                start_exit(email)
        profile, leave, attendance, activity = st.tabs(["Profile", "Leave", "Attendance", "Activity"])
        with profile:
            st.html(details_html(job_details(data, e, private=True) + personal_details(row)))
        with leave:
            if e.type == hr.CONSULTANT:
                tiles([("Comp-off balance", hr.fmt_days(data.comp_balance(e, today)))])
            else:
                year = [lv for lv in data.leaves if lv.email == email and lv.status == APPROVED and lv.start.year == today.year]
                tiles([("Leave balance", hr.fmt_days(data.balance(e, today))), (f"Paid leave in {today.year}", hr.fmt_days(sum(lv.paid for lv in year))),
                       (f"LOP in {today.year}", hr.fmt_days(sum(lv.lop for lv in year)))])
            mine = sorted((lv for lv in data.leaves if lv.email == email), key=lambda lv: lv.start, reverse=True)
            if mine:
                st.dataframe(pd.DataFrame([{"Dates": hr.fmt_range(lv.start, lv.end), "Days": lv.days, "Type": lv.kind, "Status": lv.status,
                                            "Paid": lv.paid, "LOP": lv.lop, "Reason": lv.reason, "Document": lv.document} for lv in mine]),
                             hide_index=True, width="stretch", column_config={"Document": st.column_config.LinkColumn(display_text="Open")})
            else:
                st.html('<div class="empty">No leave requests yet.</div>')
        with attendance:
            attendance_table(data, e, [today - timedelta(days=i) for i in range(31)], today)
        with activity:
            activity_table([r for r in data.raw[hr.ACTIVITY][::-1] if hr.norm_email(r["Employee Email"]) == email][:100], person_column=False)


def employees_page():
    staff_only()
    data = need_data()
    today = hr.now_ist().date()
    top, action = st.columns([3, 1], vertical_alignment="center")
    with top:
        page_header("Employees", "Everyone's details, leave, attendance and activity." if IS_VIEWER else
                    "The directory drives leave balances, approvals, birthdays and emails.")
    if IS_VIEWER:
        directory_tab(data, today)
        return
    if action.button("Add employee", type="primary", icon=":material/person_add:", width="stretch"):
        edit_employee()
    people, bulk, upload = st.tabs(["Directory", "Edit all in a table", "Import a file"])
    with people:
        gaps = [e.name for e in data.active if e.missing]
        if gaps:
            st.warning("Employment type or joining date is missing for: " + ", ".join(gaps) + ". They cannot apply for leave yet.")
        opening = [e.name for e in data.active if not e.missing and e.type != hr.CONSULTANT
                   and e.opening is None and e.joined < data.portal_start]
        if opening:
            st.warning(f"{len(opening)} people joined before this portal started and have no opening balance, so leave they already took in "
                       "Zoho People is not deducted. Enter their current Zoho balance: " + ", ".join(opening[:12]) + ("..." if len(opening) > 12 else ""))
        unpaid = [e.name for e in data.active if e.variable and e.variable_amount is None]
        if unpaid:
            st.caption(f"Variable amount not set for {len(unpaid)}: " + ", ".join(unpaid[:12]) + ("..." if len(unpaid) > 12 else ""))
        no_dob = [e.name for e in data.active if not e.born]
        if no_dob:
            st.caption(f"No date of birth for {len(no_dob)}: " + ", ".join(no_dob[:12]) + ("..." if len(no_dob) > 12 else ""))
        directory_tab(data, today)
    with bulk:
        bulk_tab(data, today)
    with upload:
        import_tab(data, today)


def directory_tab(data, today):
    chosen = st.selectbox("Open an employee", [e.email for e in sorted(data.employees, key=lambda e: e.name.lower())], index=None,
                          format_func=lambda m: data.by_email[m].name, placeholder="Choose a name to see everything about them")
    if chosen:
        employee_detail(data, chosen)
    st.dataframe(pd.DataFrame([{
        "ID": e.emp_id, "Name": e.name, "Department": e.department, "Designation": e.designation, "Type": e.type,
        "Joined": e.joined, "Birthday": hr.fmt_birthday(e.born), "Manager": data.by_email[e.manager].name if e.manager in data.by_email else e.manager,
        "Leave balance": data.balance(e, today), "Variable": e.variable or "None", "Variable amount": e.variable_amount,
        "Phone": e.phone, "Active": e.active} for e in data.employees]),
        hide_index=True, width="stretch", column_config={
            "Joined": st.column_config.DateColumn(format="DD MMM YYYY"),
            "Leave balance": st.column_config.NumberColumn(format="%.1f"),
            "Variable amount": st.column_config.NumberColumn(format="₹%d")})


def bulk_tab(data, today):
    st.caption("Useful for filling in many opening balances, variable amounts or birthdays at once. Nothing changes until you save. " + BIRTH_HELP)
    columns = [c for c in hr.SCHEMA[hr.DIRECTORY] if c != "Employee Name"]
    columns.insert(0, "Employee Name")
    number_columns = ["Opening Leave Balance", "Variable Amount"]
    rows = []
    for r in data.raw[hr.DIRECTORY]:
        row = {c: r.get(c, "") for c in columns}
        row.update({c: hr.parse_date(row[c]) for c in DATE_COLUMNS})
        row.update({c: hr.to_float(row[c], None) for c in number_columns})
        row["Employment Type"] = hr.employment_type(row["Employment Type"]) or None
        row["Variable Cycle"] = hr.variable_cycle(row["Variable Cycle"]) or hr.NO_VARIABLE
        row["Active"] = str(r.get("Active", "")).strip().lower() not in ("no", "false", "inactive", "0")
        rows.append(row)
    if not rows:
        return
    frame = pd.DataFrame(rows, columns=columns)
    for c in DATE_COLUMNS:
        frame[c] = pd.to_datetime(frame[c])
    for c in number_columns:
        frame[c] = pd.to_numeric(frame[c])
    settings = {c: st.column_config.DateColumn(format="DD-MM-YYYY", min_value=date(1900, 1, 1)) for c in DATE_COLUMNS}
    settings["Employment Type"] = st.column_config.SelectboxColumn(options=hr.EMPLOYMENT_TYPES)
    settings["Variable Cycle"] = st.column_config.SelectboxColumn(options=[hr.NO_VARIABLE] + list(hr.VARIABLE_CYCLES))
    edited = st.data_editor(frame, hide_index=True, width="stretch", key="bulk_edit", column_config=settings,
                            disabled=["Employee Email"])
    tell = st.checkbox("Email each person what changed (variable pay is never included)", key="bulk_tell")
    if st.button("Save table", type="primary"):
        plain = lambda v: "" if pd.isna(v) else v.date().isoformat() if isinstance(v, pd.Timestamp) else v
        changes = []
        for old, new in zip(frame.to_dict("records"), edited.to_dict("records")):
            diff = {c: plain(new[c]) for c in columns if plain(new[c]) != plain(old[c])}
            if "Active" in diff:
                diff["Active"] = "Yes" if diff["Active"] else "No"
            if "Manager Email" in diff:
                diff["Manager Email"] = hr.norm_email(diff["Manager Email"])
            if "Opening Leave Balance" in diff and diff["Opening Leave Balance"] != "" and not plain(new["Opening Balance Date"]):
                diff["Opening Balance Date"] = today.isoformat()
            if diff:
                changes.append({"Employee Email": hr.norm_email(new["Employee Email"]), **diff})
        if changes:
            save_employees(changes, f"{len(changes)} people updated.", tell=tell)
            st.session_state.pop("bulk_edit", None)
            st.rerun()
        else:
            st.info("There are no changes to save.")


def import_tab(data, today):
    st.markdown("Upload an employee sheet (XLSX or CSV) with a column for work email. The Zoho People export and your own employee sheet "
                "both work. People already in the directory are updated, not duplicated, and nobody is emailed.")
    file = st.file_uploader("Employee sheet", type=["xlsx", "csv"])
    if not file:
        return
    try:
        frame = pd.read_csv(file, dtype=str) if file.name.lower().endswith(".csv") else pd.read_excel(file)
        rows, warnings = hr.rows_from_import(frame.to_dict("records"), data.raw[hr.DIRECTORY], today)
    except Exception as exc:
        st.error(f"This file could not be read: {exc}")
        return
    if rows:
        st.write(f"**{len(rows)} people found.** Check the details, then import.")
        st.dataframe(pd.DataFrame(rows).fillna(""), hide_index=True, width="stretch")
    for w in warnings:
        st.warning(w)
    if not rows:
        st.error("No employees with a company email were found. The file needs a column named Email.")
    elif st.button(f"Import {len(rows)} people", type="primary"):
        for r in rows:
            if r["Employee Email"] not in data.by_email:
                r.setdefault("Active", "Yes")
                r.setdefault("Employee Name", r["Employee Email"].split("@")[0])
        save_employees(rows, f"{len(rows)} people imported.", action="Updated by import")
        st.rerun()


# ============================================================
# HR AND MANAGEMENT: ONBOARDING AND EXIT
# ============================================================
def add_task(process, email, name):
    text = st.session_state.get(f"new_task_{process}_{email}", "").strip()
    if text:
        get_store().append(hr.TASKS, {"Task ID": hr.new_id("T"), "Process": process, "Employee Email": email, "Employee Name": name,
                                      "Task": text, "Owner": st.session_state.get(f"new_owner_{process}_{email}", "HR"),
                                      "Due": hr.now_ist().date() + timedelta(days=7), "Status": PENDING})
        log_activity(f"{process} task added", email, name, text)
        st.session_state[f"new_task_{process}_{email}"] = ""
        refresh()


def onboarding_page():
    staff_only()
    data = need_data()
    today = hr.now_ist().date()
    page_header("Onboarding and exit", "Checklists for people joining and leaving. Managers and employees see their own tasks on their home page.")
    if IS_HR:
        with card("startprocess"):
            a, b, c = st.columns([2.2, 1, 1], vertical_alignment="bottom")
            chosen = a.selectbox("Start for someone already in the directory", [e.email for e in data.active], index=None,
                                 format_func=lambda m: data.by_email[m].name, placeholder="Choose an employee")
            if b.button("Start onboarding", width="stretch", disabled=not chosen):
                confirm_onboarding(chosen)
            if c.button("Start exit", width="stretch", disabled=not chosen):
                start_exit(chosen)
            st.caption("New person? Use Add employee on the Employees page. It can start onboarding in the same step.")
    groups = {}
    for r in data.raw[hr.TASKS]:
        groups.setdefault((r["Process"], hr.norm_email(r["Employee Email"]), r["Employee Name"]), []).append(r)
    running = {k: g for k, g in groups.items() if any(r["Status"] == PENDING for r in g)}
    if not running:
        st.html('<div class="panel empty" style="padding:26px 20px">Nobody is being onboarded or leaving right now.</div>')
    for (process, email, name), tasks in reversed(running.items()):
        done = sum(r["Status"] != PENDING for r in tasks)
        with card(f"process_{process}_{email.split('@')[0]}"):
            st.html(person(data.by_email.get(email) or hr.Employee(email, name), process, f"{done} of {len(tasks)} done", "info"))
            st.progress(done / len(tasks))
            with st.expander("Show the checklist", expanded=len(running) == 1):
                if IS_HR:
                    task_list(tasks, "hr", today)
                    a, b, c = st.columns([3, 1.2, 1], vertical_alignment="bottom")
                    a.text_input("Add another task", key=f"new_task_{process}_{email}", max_chars=200)
                    b.selectbox("Who does it", ["HR", "Manager", "Employee"], key=f"new_owner_{process}_{email}")
                    c.button("Add task", key=f"add_task_{process}_{email}", width="stretch", on_click=add_task, args=(process, email, name))
                else:
                    st.dataframe(pd.DataFrame(tasks)[["Task", "Owner", "Due", "Status", "Done By"]], hide_index=True, width="stretch")
    finished = [k for k in groups if k not in running]
    if finished:
        st.caption("Completed: " + ", ".join(f"{name} ({process.lower()})" for process, _, name in finished[::-1][:20]))


@st.dialog("Start onboarding?")
def confirm_onboarding(email):
    staff_only(hr_only=True)
    e = need_data().by_email[email]
    st.write(f"This creates the checklist for **{e.name}**, sends them a welcome email and informs their manager.")
    if not e.joined:
        st.error("Add the date of joining first.")
    elif st.button("Start onboarding", type="primary", width="stretch", key="onboard_go"):
        start_process("Onboarding", e, e.joined)
        flash(f"Onboarding started for {e.name}.")
        st.rerun()


# ============================================================
# HR AND MANAGEMENT: ACTIVITY LOG
# ============================================================
def activity_page():
    staff_only()
    data = need_data()
    page_header("Activity log", "Who changed what, and when. Check-ins are on the Reports page.")
    rows = data.raw[hr.ACTIVITY][::-1]
    a, b, c = st.columns([1.2, 1.2, 1.6])
    who = a.selectbox("Employee", ["Everyone"] + sorted({r["Employee Name"] for r in rows if r["Employee Name"]}))
    kind = b.selectbox("Action", ["All actions"] + sorted({r["Action"] for r in rows}))
    text = c.text_input("Search").strip().lower()
    found = [r for r in rows if who in ("Everyone", r["Employee Name"]) and kind in ("All actions", r["Action"])
             and text in f'{r["Done By"]} {r["Details"]}'.lower()]
    with card("activity"):
        activity_table(found[:500])
    emails = data.raw[hr.EMAIL_LOG][::-1][:50]
    with card("emaillog"):
        heading("Automatic emails", "Birthdays, work anniversaries, feedback calls, variable pay, attendance reports and reminders.")
        if emails:
            st.dataframe(pd.DataFrame(emails)[["Time", "Type", "Subject", "Status", "Sent To"]], hide_index=True, width="stretch")
        else:
            st.html('<div class="empty">None sent yet.</div>')


# ============================================================
# HR AND MANAGEMENT: REPORTS
# ============================================================
def reports_page():
    staff_only()
    data = need_data()
    today = hr.now_ist().date()
    page_header("Reports", "Attendance, absences, leave balances and variable pay.")
    months = [hr.add_months(today.replace(day=1), -i) for i in range(12)]
    chosen = st.selectbox("Month", months, format_func=lambda d: f"{d:%B %Y}")
    rows = data.report(data.active, chosen.year, chosen.month, today)
    frame = pd.DataFrame(rows)
    if frame.empty:
        st.info("Add employees first.")
        return
    if data.tracked_from > chosen:
        st.caption(f"Attendance is counted from {hr.fmt_date(data.tracked_from)}, as set in Settings.")
    attendance, balances, variable, daily = st.tabs(["Attendance", "Leave balances", "Variable pay", "One employee"])
    with attendance:
        tiles([("Total LOP days", hr.fmt_days(frame["Total LOP"].sum())), ("Late check-ins", int(frame["Late In"].sum())),
               ("Missed check-outs", int(frame["Missed Check-out"].sum())), ("Short days", int(frame["Short Hours"].sum()))])
        st.dataframe(frame.drop(columns=["Email", "Manager Email"]), hide_index=True, width="stretch")
        a, b = st.columns(2)
        a.download_button("Download Excel report", lambda: hr.attendance_workbook(data, chosen.year, chosen.month, today)[0],
                          f"attendance_{chosen:%Y_%m}.xlsx", hr.XLSX, icon=":material/download:", width="stretch",
                          help="Includes every absence with its leave approval, and all late check-ins.")
        if IS_HR and b.button("Email each manager their team's report", icon=":material/mail:", width="stretch"):
            email_reports(frame, chosen, data)
    with balances:
        table = pd.DataFrame([{"Employee ID": e.emp_id, "Employee": e.name, "Type": "Probation" if e.on_probation(today) else e.type,
                               "Leave balance": data.balance(e, today), "Comp-off balance": data.comp_balance(e, today),
                               "Next work anniversary": hr.fmt_date(hr.next_occurrence(e.joined, today + timedelta(days=1)))} for e in data.active])
        st.dataframe(table, hide_index=True, width="stretch")
        st.download_button("Download CSV", table.to_csv(index=False).encode("utf-8-sig"), f"leave_balances_{today}.csv", "text/csv",
                           icon=":material/download:")
    with variable:
        st.caption(f"HR gets this list by email on the {hr.VARIABLE_EMAIL_DAY}rd of every month. Set each person's cycle and amount on the Employees page.")
        when = st.selectbox("Due in", [hr.add_months(today.replace(day=1), i) for i in range(12)], format_func=lambda d: f"{d:%B %Y}")
        due = hr.variable_rows(data, hr.variable_due(data, when.year, when.month))
        if due:
            st.dataframe(pd.DataFrame(due, columns=hr.VARIABLE_HEADERS).astype(str), hide_index=True, width="stretch")
            st.download_button("Download Excel", lambda: hr.make_workbook([("Variable pay", hr.VARIABLE_HEADERS, due)]),
                               f"variable_pay_{when:%Y_%m}.xlsx", hr.XLSX, icon=":material/download:")
        else:
            st.html(f'<div class="empty">Nobody has variable pay due in {when:%B %Y}.</div>')
    with daily:
        email = st.selectbox("Employee", [e.email for e in data.active], format_func=lambda m: data.by_email[m].name)
        last = calendar.monthrange(chosen.year, chosen.month)[1]
        with card("empmonth"):
            attendance_table(data, data.by_email[email],
                             [d for d in (chosen + timedelta(days=i) for i in range(last)) if d <= today], today)


@st.dialog("Email attendance reports?")
def email_reports(frame, month, data):
    groups = {m: g for m, g in frame.groupby("Manager Email") if hr.is_company_email(m)}
    if not groups:
        st.warning("No reporting managers are set in the directory.")
        return
    st.write(f"The {month:%B %Y} report goes to {len(groups)} managers. Each one sees only their own team:")
    st.caption(", ".join(data.by_email[m].name if m in data.by_email else m for m in groups))
    if st.button("Send reports", type="primary", width="stretch"):
        columns = ["Employee", "Present", "Paid Leave", "Total LOP", "Late In", "Early Out", "Missed Check-out"]
        mailer, messages = get_mailer(), []
        for manager, group in groups.items():
            head = "".join(f'<th style="padding:8px;text-align:left;background:#f5f6fa;">{c}</th>' for c in columns)
            body = "".join("<tr>" + "".join(f'<td style="padding:8px;border-bottom:1px solid #eceef4;">'
                           f'{escape(hr.fmt_days(v) if isinstance(v, (int, float)) else str(v))}</td>' for v in line) + "</tr>"
                           for line in group[columns].itertuples(index=False))
            title = f"Team attendance report: {month:%B %Y}"
            messages.append(mailer.build(manager, title, f"{title}. The full report is attached.", hr.email_layout(
                "Attendance", title, f'<table style="width:100%;border-collapse:collapse;font-size:13px;"><tr>{head}</tr>{body}</table>'),
                reply_to=ME.email, attachments=((f"attendance_{month:%Y_%m}.csv", "text/csv", group.to_csv(index=False).encode("utf-8-sig")),)))
        try:
            with st.spinner("Sending..."):
                failed = mailer.send(messages)
            log_activity("Attendance reports emailed to managers", details=f"{month:%B %Y}")
            flash(f"Reports sent to {len(messages) - len(failed)} of {len(messages)} managers.")
            st.rerun()
        except Exception as exc:
            st.error(f"The reports could not be sent: {exc}")


# ============================================================
# HR: SETTINGS
# ============================================================
def save_setting(key, value):
    if not get_store().update(hr.SETTINGS, {"Key": key}, {"Value": value}):
        get_store().append(hr.SETTINGS, {"Key": key, "Value": value})
    log_activity("Setting changed", details=f"{key}: {value}")
    refresh()


def settings_page():
    staff_only(hr_only=True)
    data = need_data()
    today = hr.now_ist().date()
    page_header("Settings", "Who gets emails, holidays and system checks.")
    with card("notify"):
        heading("Email notifications")
        with st.form("notify_form", border=False):
            people = st.text_input("Email these people whenever a leave is approved or cancelled", ", ".join(data.notify),
                                   help="Separate addresses with commas.")
            viewers = st.text_input("Management (can see every employee's details, leave, attendance and variable pay, but not change them)",
                                    ", ".join(sorted(data.viewers)))
            admins = st.text_input("Extra HR admins (full access to this section)", ", ".join(sorted(data.admins - {HR_EMAIL})))
            if st.form_submit_button("Save", type="primary"):
                wrong = [e for e in hr.split_emails(people) + hr.split_emails(viewers) + hr.split_emails(admins) if not hr.is_company_email(e)]
                if wrong:
                    st.error(f"Only {COMPANY_DOMAIN} addresses can be used: " + ", ".join(wrong))
                elif not hr.split_emails(people):
                    st.error("Enter at least one address for leave notifications.")
                else:
                    for key, new, old in ((hr.SET_NOTIFY, people, data.notify), (hr.SET_VIEWERS, viewers, data.viewers),
                                          (hr.SET_ADMINS, admins, data.admins - {HR_EMAIL})):
                        if set(hr.split_emails(new)) != set(old):
                            save_setting(key, ", ".join(hr.split_emails(new)))
                    flash("Settings saved.")
                    st.rerun()
    a, b = st.columns(2, gap="medium")
    with a, card("holidaysetup"):
        heading("Holidays", "Holidays are not counted as leave or absence.")
        with st.form("holiday_form", border=False, clear_on_submit=True):
            x, y = st.columns([1.4, 1])
            name = x.text_input("Holiday")
            day = y.date_input("Date", None, format="DD-MM-YYYY")
            some = st.checkbox("Only for selected employees")
            if st.form_submit_button("Add holiday"):
                if not name.strip() or not day:
                    st.error("Enter a name and a date.")
                elif day in data.holidays or day in data.partial_holidays:
                    st.error("There is already a holiday on that date.")
                else:
                    get_store().append(hr.HOLIDAYS, {"Date": day, "Holiday": name.strip(), "Applies To": hr.SELECTED_ONLY if some else ""})
                    log_activity("Holiday added", details=f"{name.strip()}, {hr.fmt_date(day)}")
                    refresh()
                    flash("Holiday added." + (" Now choose who gets it." if some else ""))
                    st.rerun()
        coming = sorted([(d, n, None) for d, n in data.holidays.items() if d >= today] +
                        [(d, n, who) for d, (n, who) in data.partial_holidays.items() if d >= today], key=lambda h: h[0])
        if not any(d.year > today.year for d, _, _ in coming) and today.month >= 11:
            st.warning(f"No holidays are listed for {today.year + 1} yet.")
        for d, n, who in coming:
            x, y = st.columns([3.2, 1.3], vertical_alignment="center")
            x.write(f"{n}, {hr.fmt_date(d, True)}" + ("" if who is None else f"  \n:orange[Selected employees: {len(who) or 'nobody chosen yet'}]"))
            with y.popover("Change", width="stretch"):
                if who is not None:
                    emails = [e.email for e in data.active]
                    picked = st.multiselect("Who gets this holiday", emails, sorted(who & set(emails)), key=f"who_{d}",
                                            format_func=lambda m: data.by_email[m].name)
                    if st.button("Save people", key=f"save_who_{d}", type="primary", width="stretch"):
                        get_store().update(hr.HOLIDAYS, {"Date": d.isoformat()}, {"Applies To": ", ".join(picked) or hr.SELECTED_ONLY})
                        log_activity("Holiday changed", details=f"{n}: {len(picked)} people")
                        refresh()
                        flash("Holiday saved.")
                        st.rerun()
                if st.button("Remove holiday", key=f"hol_{d}", width="stretch"):
                    get_store().delete(hr.HOLIDAYS, {"Date": d.isoformat()})
                    log_activity("Holiday removed", details=f"{n}, {hr.fmt_date(d)}")
                    refresh()
                    st.rerun()
    with b, card("system"):
        heading("System")
        st.link_button("Open the HR Google Sheet", get_store().url, icon=":material/table:", width="stretch")
        if st.button("Send me a test email", icon=":material/mail:", width="stretch"):
            try:
                title = "The HR Portal can send email"
                sent, failed = get_mailer().send_to_each([ME.email], title, title, hr.email_layout("Test", title, "<p>Everything is set up correctly.</p>"))
                st.success(f"Sent to {ME.email}.") if sent else st.error(failed[0][1])
            except Exception as exc:
                st.error(f"The email could not be sent: {exc}")
        if st.button("Send all automatic emails that are due now", icon=":material/schedule_send:", width="stretch"):
            try:
                with st.spinner("Sending..."):
                    sent = hr.send_scheduled_emails(get_store(), get_mailer())
                refresh()
                st.success("Sent: " + ", ".join(sent)) if sent else st.info("Nothing to send. Everything due is already sent, or it is before 8 AM.")
            except Exception as exc:
                st.error(f"The emails could not be sent: {exc}")
        start = st.date_input("Count attendance from", data.tracked_from, format="DD-MM-YYYY",
                              help="Days before this are not counted as absent in reports.")
        if st.button("Save attendance start", width="stretch", disabled=start == data.tracked_from):
            save_setting(hr.SET_TRACK, start.isoformat())
            flash("Settings saved.")
            st.rerun()
    with card("schedule"):
        heading("What the portal emails by itself")
        st.markdown(f"""
| When | What | Who gets it |
|---|---|---|
| Birthday | Birthday wishes | Everyone |
| Work anniversary | Congratulations | Everyone |
| {hr.FEEDBACK_AFTER_DAYS} days after a work anniversary | Reminder for the yearly feedback call | Reporting manager |
| {hr.VARIABLE_EMAIL_DAY}rd of the month | Variable pay sheet | HR |
| Last day of the month, 8 PM | Attendance, absence and late report | HR |
| {hr.PROBATION_REMINDER_DAYS} days before probation ends | Reminder to confirm or extend | Reporting manager and HR |
| Leave request waiting {hr.PENDING_REMINDER_DAYS} days | Reminder to decide | Reporting manager |
| Onboarding or exit task overdue | Weekly reminder | Whoever has the task |
""")
        st.caption("Emails go out when anyone opens the portal after the time above. If nobody opens it that day, they go out at the next visit.")


# ============================================================
# REIMBURSEMENTS
# ============================================================
@st.cache_resource(show_spinner=False)
def get_or_create_spreadsheet():
    gc, _ = google_clients()
    try:
        sh = gc.open(REIMBURSEMENT_SHEET_NAME)
    except gspread.SpreadsheetNotFound:
        sh = gc.create(REIMBURSEMENT_SHEET_NAME)

        # Share with HR so the HR account can access it.
        try:
            sh.share(HR_EMAIL, perm_type="user", role="writer", notify=False)
        except Exception:
            pass

    try:
        ws = sh.worksheet("Reimbursements")
    except gspread.WorksheetNotFound:
        ws = sh.add_worksheet(title="Reimbursements", rows=2000, cols=20)

    headers = [
        "Submission ID", "Submission Date", "Employee Name", "Employee Email",
        "Submission Month", "Claim Month", "Reimbursement Type",
        "Invoice No.", "Invoice Amount", "Eligible Amount",
        "Document Name", "Drive File URL", "Status"
    ]

    current = ws.row_values(1)
    if current != headers:
        ws.update(range_name="A1:M1", values=[headers])
        try:
            ws.freeze(rows=1)
        except Exception:
            pass

    return sh, ws


def get_employee_submissions(employee_email):
    _, ws = get_or_create_spreadsheet()
    rows = ws.get_all_records()

    email = employee_email.strip().lower()
    return [r for r in rows if str(r.get("Employee Email", "")).strip().lower() == email]


def latest_claimed_month_index(rows):
    indices = []
    for r in rows:
        val = str(r.get("Claim Month", "")).strip()
        if not val:
            continue
        try:
            y, m = parse_month_key(val)
            indices.append(month_index(y, m))
        except Exception:
            continue
    return max(indices) if indices else None


def get_eligible_month_options(history):
    submission_y, submission_m = current_submission_month()
    end_idx = month_index(submission_y, submission_m)

    last_idx = latest_claimed_month_index(history)
    earliest_idx = end_idx - 2

    if last_idx is not None:
        earliest_idx = max(earliest_idx, last_idx + 1)

    # If the employee has no remaining months after a very recent claim,
    # show the next 3-month window.
    if earliest_idx > end_idx:
        return []

    options = []
    for idx in range(earliest_idx, end_idx + 1):
        y = idx // 12
        m = idx % 12 + 1
        options.append((month_key(y, m), month_label(y, m)))
    return options


def upload_to_drive(uploaded_file, employee_name, claim_month, reimbursement_type, invoice_no):
    _, drive = google_clients()
    folder_id = REIMBURSEMENT_DRIVE_FOLDER_ID

    safe_employee = "".join(c if c.isalnum() or c in " _-" else "_" for c in employee_name).strip()
    safe_type = "".join(c if c.isalnum() or c in " _-" else "_" for c in reimbursement_type).strip()
    original = uploaded_file.name
    suffix = Path(original).suffix.lower()
    filename = f"{safe_employee}_{claim_month}_{safe_type}_Invoice_{invoice_no}_{uuid.uuid4().hex[:8]}{suffix}"

    metadata = {
        "name": filename,
        "parents": [folder_id],
        "description": f"Reimbursement bill submitted by {employee_name} for {claim_month}.",
    }

    file_bytes = uploaded_file.getvalue()
    media = MediaIoBaseUpload(
        io.BytesIO(file_bytes),
        mimetype=uploaded_file.type or "application/octet-stream",
        resumable=False,
    )
    created = drive.files().create(
        body=metadata,
        media_body=media,
        fields="id,name,webViewLink",
        supportsAllDrives=True,
    ).execute()

    return created.get("id"), created.get("name"), created.get("webViewLink")


def save_reimbursement_to_google(submission):
    sh, ws = get_or_create_spreadsheet()

    rows_to_append = []

    for item in submission["items"]:
        rows_to_append.append(
            [
                submission["submission_id"],
                submission["submission_date"],
                submission["employee_name"],
                submission["employee_email"],
                submission["submission_month"],
                item["claim_month"],
                item["reimbursement_type"],
                item["invoice_no"],
                item["invoice_amount"],
                item["eligible_amount"],
                item["document_name"],
                item["drive_url"],
                "Submitted",
            ]
        )

    if rows_to_append:
        ws.append_rows(
            rows_to_append,
            value_input_option="RAW",
        )

    return sh.url


def send_reimbursement_hr_email(submission):
    by_month = {}
    for item in submission["items"]:
        by_month.setdefault(item["claim_month"], []).append(item)

    month_blocks = []
    for mkey in sorted(by_month.keys()):
        items = by_month[mkey]
        my, mm = parse_month_key(mkey)
        rows = ""
        month_claimed = 0
        month_eligible = 0
        for item in items:
            month_claimed += item["invoice_amount"]
            month_eligible += item["eligible_amount"]
            rows += f"""
            <tr>
                <td style="padding:10px;border-bottom:1px solid #eee;">{escape(item["reimbursement_type"])}</td>
                <td style="padding:10px;border-bottom:1px solid #eee;">Invoice {item["invoice_no"]}</td>
                <td style="padding:10px;border-bottom:1px solid #eee;text-align:right;">₹{item["invoice_amount"]:,.2f}</td>
                <td style="padding:10px;border-bottom:1px solid #eee;text-align:right;font-weight:700;">₹{item["eligible_amount"]:,.2f}</td>
            </tr>
            """
        month_blocks.append(f"""
        <div style="margin:22px 0 10px;font-size:16px;font-weight:700;color:#17233c;">
            {escape(month_label(my, mm))}
        </div>
        <table style="width:100%;border-collapse:collapse;font-size:13px;">
            <thead>
                <tr style="background:#f7f5ff;">
                    <th style="padding:10px;text-align:left;">Type</th>
                    <th style="padding:10px;text-align:left;">Invoice</th>
                    <th style="padding:10px;text-align:right;">Claimed</th>
                    <th style="padding:10px;text-align:right;">Eligible</th>
                </tr>
            </thead>
            <tbody>{rows}</tbody>
        </table>
        <div style="margin-top:8px;text-align:right;font-size:13px;color:#667085;">
            Month claimed: <b>₹{month_claimed:,.2f}</b>
            &nbsp;&nbsp; | &nbsp;&nbsp;
            Month eligible: <b style="color:#5c43d4;">₹{month_eligible:,.2f}</b>
        </div>
        """)

    html = f"""
    <div style="margin:0;padding:0;background:#f5f6fa;font-family:Arial,Helvetica,sans-serif;">
      <div style="max-width:760px;margin:0 auto;padding:28px 12px;">
        <div style="background:#173f70;border-radius:16px 16px 0 0;padding:24px 28px;color:#fff;">
          <div style="font-size:12px;letter-spacing:1px;text-transform:uppercase;opacity:.8;">Germane Media LLC</div>
          <div style="font-size:25px;font-weight:700;margin-top:6px;">New Reimbursement Submission</div>
          <div style="font-size:13px;opacity:.82;margin-top:5px;">Employee reimbursement request received</div>
        </div>

        <div style="background:#fff;padding:26px 28px;border:1px solid #e6e8ee;border-top:0;border-radius:0 0 16px 16px;">
          <div style="display:flex;justify-content:space-between;gap:20px;flex-wrap:wrap;">
            <div>
              <div style="font-size:11px;color:#8a93a5;text-transform:uppercase;">Employee</div>
              <div style="font-size:16px;font-weight:700;color:#17233c;margin-top:3px;">{escape(submission["employee_name"])}</div>
              <div style="font-size:13px;color:#667085;margin-top:2px;">{escape(submission["employee_email"])}</div>
            </div>
            <div style="text-align:right;">
              <div style="font-size:11px;color:#8a93a5;text-transform:uppercase;">Submission ID</div>
              <div style="font-size:13px;font-weight:700;color:#17233c;margin-top:3px;">{escape(submission["submission_id"])}</div>
              <div style="font-size:13px;color:#667085;margin-top:2px;">{escape(submission["submission_date"])}</div>
            </div>
          </div>

          {''.join(month_blocks)}

          <div style="margin-top:26px;padding:18px;border-radius:13px;background:#f6f3ff;border:1px solid #e1d9ff;">
            <div style="font-size:11px;color:#6b5aa8;text-transform:uppercase;font-weight:700;">Total reimbursement requested</div>
            <div style="font-size:28px;font-weight:800;color:#5c43d4;margin-top:3px;">₹{submission["total_eligible"]:,.2f}</div>
            <div style="font-size:12px;color:#667085;margin-top:3px;">Total invoice value: ₹{submission["total_claimed"]:,.2f}</div>
          </div>

          <div style="margin-top:22px;font-size:12px;color:#7b8496;line-height:1.6;">
            Please verify the supporting documents and process the reimbursement as per company policy.
          </div>
        </div>
      </div>
    </div>
    """

    text = (f"New reimbursement submission from {submission['employee_name']}.\n"
            f"Total claimed: ₹{submission['total_claimed']:,.2f}\n"
            f"Total eligible: ₹{submission['total_eligible']:,.2f}\n")
    mailer = get_mailer()
    failed = mailer.send([mailer.build(
        HR_EMAIL, f"Reimbursement Submission | {submission['employee_name']} | {submission['submission_id']}",
        text, html, sender="Germane Media Reimbursement Portal", reply_to=submission["employee_email"])])
    if failed:
        raise RuntimeError(failed[0][1])

def reimbursement_page():
    page_header("Reimbursements", "Claim up to 3 months at a time, with a bill for every amount.")
    today = hr.now_ist().date()
    closed = today.day > REIMBURSEMENT_CUTOFF_DAY

    done = st.session_state.get("reimbursement_success")
    if done:
        with card("rdone"):
            heading("Reimbursement submitted", f'{done["submission_id"]}. The bills are in Google Drive.')
            for mkey in sorted({x["claim_month"] for x in done["items"]}):
                items = [x for x in done["items"] if x["claim_month"] == mkey]
                st.write(f'**{month_label(*parse_month_key(mkey))}**: claimed ₹{sum(x["invoice_amount"] for x in items):,.2f}, '
                         f'eligible ₹{sum(x["eligible_amount"] for x in items):,.2f}')
            st.success(f'Total reimbursement requested: ₹{done["total_eligible"]:,.2f}')
            if st.button("Close"):
                st.session_state.reimbursement_success = None
                st.rerun()

    if closed:
        ny, nm = add_months(today.year, today.month, 1)
        st.warning(f"The {today:%B %Y} submission window has closed. Please submit in {month_label(ny, nm)}, by the 22nd.")
    else:
        st.info(f"Submissions are open until {REIMBURSEMENT_CUTOFF_DAY} {today:%B}.")

    with st.expander("Reimbursement rules"):
        st.markdown("""
- Full-time employees and interns are eligible. Consultants need specific management approval.
- One submission can cover up to 3 months. A missed month eventually falls outside the 3-month window.
- Submit by the 22nd, with a supporting document for each claim.
- Wi-Fi / Internet, Gym / Health and Course: up to ₹1,000 each per month, 1 invoice per month.
- Other Reimbursement: no ₹1,000 cap, multiple invoices allowed.
""")

    try:
        history = get_employee_submissions(ME.email)
    except Exception as exc:
        st.error(f"Your earlier claims could not be loaded, so new claims are paused. Please try again. Details: {exc}")
        return
    new, past = st.tabs(["New claim", "My claims"])
    with past:
        if history:
            st.dataframe(pd.DataFrame(history)[["Submission ID", "Submission Date", "Claim Month", "Reimbursement Type",
                                                "Invoice Amount", "Eligible Amount", "Status"]][::-1], hide_index=True, width="stretch")
        else:
            st.caption("You have not submitted a claim yet.")
        if IS_HR:
            try:
                st.link_button("Open the reimbursement Google Sheet", get_or_create_spreadsheet()[0].url, icon=":material/table:")
            except Exception:
                pass
    with new:
        if closed:
            st.caption("New claims open again on the 1st.")
        else:
            reimbursement_form(history)


def reimbursement_form(history):
    options = dict(get_eligible_month_options(history))
    if not options:
        st.info("No months are available to claim now. Your recent months have already been submitted.")
        return
    with card("rmonths"):
        heading("1. Choose months")
        selected_keys = sorted(st.multiselect("Months", list(options), format_func=options.get, max_selections=3,
                                              key="reimbursement_months", label_visibility="collapsed", placeholder="Up to 3 months"))
    if not selected_keys:
        return

    all_items, untyped = [], []
    for mkey in selected_keys:
        with card(f"rm_{mkey}"):
            heading(f"2. {options[mkey]}", "Choose everything you are claiming for this month.")
            types = st.multiselect("Reimbursement types", list(REIMBURSEMENT_TYPES), key=f"types_{mkey}", label_visibility="collapsed")
            if not types:
                untyped.append(mkey)
            for rtype in types:
                config = REIMBURSEMENT_TYPES[rtype]
                key = f"{mkey}_{rtype}"
                st.markdown(f"**{rtype}**")
                if config["max_invoices"] == 1:
                    a, b = st.columns([1, 2])
                    amount = a.number_input("Amount (₹)", min_value=0.0, step=100.0, key=f"amount_{key}")
                    files = [b.file_uploader("Invoice or supporting document", type=["pdf", "jpg", "jpeg", "png"], key=f"file_{key}")]
                    amounts = [amount]
                    if amount > config["monthly_limit"]:
                        a.caption(f'Capped at ₹{config["monthly_limit"]:,}.')
                else:
                    files = st.file_uploader("Invoices or supporting documents", type=["pdf", "jpg", "jpeg", "png"],
                                             accept_multiple_files=True, key=f"files_{key}")
                    amounts = [st.number_input(f"Amount for {f.name} (₹)", min_value=0.0, step=100.0, key=f"other_{key}_{f.file_id}")
                               for f in files]
                    if not files:
                        untyped.append(mkey)
                for number, (amount, file) in enumerate(zip(amounts, files), start=1):
                    all_items.append({"claim_month": mkey, "reimbursement_type": rtype, "invoice_no": number,
                                      "invoice_amount": float(amount), "eligible_amount": float(calculate_eligible(rtype, amount)),
                                      "file": file})

    total_claimed = sum(x["invoice_amount"] for x in all_items)
    total_eligible = sum(x["eligible_amount"] for x in all_items)
    with card("rreview"):
        heading("3. Review and submit", "Subject to HR verification and approval.")
        if all_items:
            st.dataframe(pd.DataFrame([{"Month": options[x["claim_month"]], "Type": x["reimbursement_type"], "Invoice": x["invoice_no"],
                                        "Amount": x["invoice_amount"], "Eligible": x["eligible_amount"],
                                        "Bill": "Attached" if x["file"] else "Missing"} for x in all_items]),
                         hide_index=True, width="stretch", column_config={
                             c: st.column_config.NumberColumn(format="₹%.2f") for c in ("Amount", "Eligible")})
        tiles([("Total invoice value", f"₹{total_claimed:,.2f}"), ("Eligible reimbursement", f"₹{total_eligible:,.2f}")])
        declaration = st.checkbox("I confirm that the information is correct and the documents are genuine.", key="reimbursement_declaration")
        submit = st.button("Submit reimbursement", type="primary", width="stretch")
    if not submit:
        return

    errors = []
    if not declaration:
        errors.append("Please confirm the declaration before submitting.")
    errors += [f"Please complete the claim for {options[m]}, or remove that month." for m in dict.fromkeys(untyped)]
    for item in all_items:
        where = f'{options[item["claim_month"]]}, {item["reimbursement_type"]}, invoice {item["invoice_no"]}'
        if item["invoice_amount"] <= 0:
            errors.append(f"Please enter an amount for {where}.")
        if item["file"] is None:
            errors.append(f"Please upload the document for {where}.")
    if not errors:
        try:
            claimed = {str(r.get("Claim Month", "")).strip() for r in get_employee_submissions(ME.email)}
            repeated = [options[m] for m in selected_keys if m in claimed]
            if repeated:
                errors.append("Already submitted: " + ", ".join(repeated))
        except Exception as exc:
            errors.append(f"Your earlier claims could not be checked. Please try again. Details: {exc}")
    if errors:
        for err in errors:
            st.error(err)
        return

    submission = {
        "submission_id": hr.new_id("RMB"), "submission_date": hr.now_ist().strftime("%d %b %Y, %I:%M %p"),
        "employee_name": ME.name, "employee_email": ME.email,
        "submission_month": month_key(*current_submission_month()),
        "total_claimed": total_claimed, "total_eligible": total_eligible, "items": [],
    }
    with st.spinner("Uploading bills and saving your claim..."):
        try:
            for item in all_items:
                file_id, file_name, drive_url = upload_to_drive(item["file"], ME.name, item["claim_month"],
                                                                item["reimbursement_type"], item["invoice_no"])
                submission["items"].append({**item, "document_name": file_name,
                                            "drive_url": drive_url or f"https://drive.google.com/file/d/{file_id}/view"})
            save_reimbursement_to_google(submission)
        except Exception as exc:
            st.error(f"The claim could not be saved. Please try again or contact HR. Details: {exc}")
            return
        try:
            send_reimbursement_hr_email(submission)
            flash("Reimbursement submitted and HR has been emailed.")
        except Exception as exc:
            flash(f"Claim saved, but the email to HR was not sent: {exc}", ":material/warning:")
    st.session_state.reimbursement_success = submission
    st.rerun()


# ============================================================
# JOB REFERRALS
# ============================================================
@st.cache_resource(show_spinner=False)
def get_or_create_job_referral_spreadsheet():
    gc, _ = google_clients()

    try:
        sh = gc.open(JOB_REFERRAL_SHEET_NAME)
    except gspread.SpreadsheetNotFound:
        sh = gc.create(JOB_REFERRAL_SHEET_NAME)

    # Make sure HR can open and manage the sheet.
    try:
        sh.share(HR_EMAIL, perm_type="user", role="writer", notify=False)
    except Exception:
        pass

    try:
        jobs_ws = sh.worksheet("Job Openings")
    except gspread.WorksheetNotFound:
        jobs_ws = sh.add_worksheet(title="Job Openings", rows=500, cols=5)

    job_headers = ["Job Title", "JD Link"]
    if jobs_ws.row_values(1) != job_headers:
        jobs_ws.update(range_name="A1:B1", values=[job_headers])
        try:
            jobs_ws.freeze(rows=1)
        except Exception:
            pass

    try:
        referrals_ws = sh.worksheet("Referrals")
    except gspread.WorksheetNotFound:
        referrals_ws = sh.add_worksheet(title="Referrals", rows=5000, cols=20)

    referral_headers = [
        "Referral ID",
        "Date",
        "Job Title",
        "JD Link",
        "Referring Employee",
        "Employee Email",
        "Candidate Name",
        "Candidate Phone",
        "Candidate Email",
        "Resume Name",
        "Resume URL",
        "Status",
    ]
    if referrals_ws.row_values(1) != referral_headers:
        referrals_ws.update(range_name="A1:L1", values=[referral_headers])
        try:
            referrals_ws.freeze(rows=1)
        except Exception:
            pass

    return sh, jobs_ws, referrals_ws


@st.cache_data(ttl=30, show_spinner=False)
def get_job_openings():
    _, jobs_ws, _ = get_or_create_job_referral_spreadsheet()
    rows = jobs_ws.get_all_records()

    jobs = []
    for row in rows:
        title = str(row.get("Job Title", "")).strip()
        jd_link = str(row.get("JD Link", "")).strip()
        if title:
            jobs.append({
                "job_title": title,
                "jd_link": jd_link,
            })
    return jobs


def referral_already_exists(candidate_email, job_title):
    _, _, referrals_ws = get_or_create_job_referral_spreadsheet()
    rows = referrals_ws.get_all_records()

    candidate_email = candidate_email.strip().lower()
    job_title = job_title.strip().lower()

    for row in rows:
        existing_email = str(row.get("Candidate Email", "")).strip().lower()
        existing_job = str(row.get("Job Title", "")).strip().lower()
        if existing_email == candidate_email and existing_job == job_title:
            return True

    return False


def upload_referral_resume(uploaded_file, candidate_name, job_title, referral_id):
    _, drive = google_clients()

    safe_candidate = "".join(
        c if c.isalnum() or c in " _-" else "_"
        for c in candidate_name
    ).strip()

    safe_job = "".join(
        c if c.isalnum() or c in " _-" else "_"
        for c in job_title
    ).strip()

    original_name = uploaded_file.name
    suffix = Path(original_name).suffix.lower()
    filename = f"{referral_id}_{safe_candidate}_{safe_job}{suffix}"

    metadata = {
        "name": filename,
        "parents": [JOB_REFERRAL_DRIVE_FOLDER_ID],
        "description": (
            f"Employee referral resume for {job_title}. "
            f"Referral ID: {referral_id}."
        ),
    }

    file_bytes = uploaded_file.getvalue()
    media = MediaIoBaseUpload(
        io.BytesIO(file_bytes),
        mimetype=uploaded_file.type or "application/octet-stream",
        resumable=False,
    )

    created = drive.files().create(
        body=metadata,
        media_body=media,
        fields="id,name,webViewLink",
        supportsAllDrives=True,
    ).execute()

    file_id = created.get("id")
    file_url = created.get("webViewLink") or f"https://drive.google.com/file/d/{file_id}/view"

    return file_id, created.get("name"), file_url


def save_job_referral(referral):
    sh, _, referrals_ws = get_or_create_job_referral_spreadsheet()

    referrals_ws.append_row(
        [
            referral["referral_id"],
            referral["date"],
            referral["job_title"],
            referral["jd_link"],
            referral["employee_name"],
            referral["employee_email"],
            referral["candidate_name"],
            referral["candidate_phone"],
            referral["candidate_email"],
            referral["resume_name"],
            referral["resume_url"],
            "Submitted",
        ],
        value_input_option="RAW",
    )

    return sh.url


def send_job_referral_emails(referral):
    r, mailer = referral, get_mailer()
    signature = "\n\nRegards,\nGermane Media LLC HR"
    messages = [
        # 1. Confirmation to the employee who made the referral.
        mailer.build(r["employee_email"], f"Referral Submitted | {r['job_title']} | {r['referral_id']}",
                     f"Hi {r['employee_name']},\n\nYour employee referral has been submitted successfully.\n\n"
                     f"Referral ID: {r['referral_id']}\nPosition: {r['job_title']}\nCandidate: {r['candidate_name']}\n\n"
                     f"HR has been notified and will review the referral.{signature}",
                     sender="Germane Media Job Referral Portal"),
        # 2. Notification to the candidate.
        mailer.build(r["candidate_email"], f"You have been referred for {r['job_title']} | Germane Media LLC",
                     f"Hi {r['candidate_name']},\n\nYou have been referred by {r['employee_name']} for the position of "
                     f"{r['job_title']} at Germane Media LLC.\n\nOur HR team will review your referral and contact you if your "
                     f"profile is shortlisted for the next stage.{signature}", sender="Germane Media LLC"),
        # 3. Notification to HR, with the resume attached.
        mailer.build(HR_EMAIL, f"New Employee Referral | {r['job_title']} | {r['referral_id']}",
                     f"New employee referral received.\n\nReferral ID: {r['referral_id']}\nDate: {r['date']}\n\n"
                     f"Position: {r['job_title']}\nJD: {r['jd_link']}\n\n"
                     f"Referring Employee: {r['employee_name']}\nEmployee Email: {r['employee_email']}\n\n"
                     f"Candidate Name: {r['candidate_name']}\nCandidate Phone: {r['candidate_phone']}\n"
                     f"Candidate Email: {r['candidate_email']}\n\nResume: {r['resume_url']}\n",
                     sender="Germane Media Job Referral Portal", reply_to=r["employee_email"],
                     attachments=((r["resume_original_name"], r["resume_type"], r["resume_bytes"]),)),
    ]
    failed = mailer.send(messages)
    if failed:
        raise RuntimeError(", ".join(f"{to} ({error})" for to, error in failed))

def job_referral_page():
    page_header("Job referrals", "Refer suitable candidates for current Germane Media openings.")
    try:
        jobs = get_job_openings()
    except Exception as exc:
        st.error(f"The current openings could not be loaded. Please try again. Details: {exc}")
        return
    if IS_HR:
        try:
            st.link_button("Open the referral Google Sheet", get_or_create_job_referral_spreadsheet()[0].url, icon=":material/table:")
        except Exception:
            pass

    done = st.session_state.get("referral_success")
    if done:
        st.success(f"**{done['candidate_name']}** has been referred for **{done['job_title']}**. Referral ID: {done['referral_id']}")
        if st.button("Refer someone else"):
            st.session_state.referral_success = None
            st.rerun()
        return

    job = st.session_state.get("selected_referral_job")
    if job:
        referral_form(job)
        return
    if not jobs:
        st.info("There are no open positions right now. Please check again later.")
    for index, job in enumerate(jobs):
        with card(f"job_{index}"):
            a, b, c = st.columns([3.4, 1.3, 1], vertical_alignment="center")
            a.html(f'<div class="hd">{escape(job["job_title"])}</div>')
            link = job["jd_link"].strip()
            if link:
                b.link_button("Job description", link if link.lower().startswith(("http://", "https://")) else "https://" + link.lstrip("/"),
                              icon=":material/open_in_new:", width="stretch")
            else:
                b.caption("No job description link")
            if c.button("Refer", key=f"refer_job_{index}", type="primary", width="stretch"):
                st.session_state.selected_referral_job = job
                st.rerun()


def referral_form(job):
    if st.button("Back to openings", icon=":material/arrow_back:"):
        st.session_state.selected_referral_job = None
        st.rerun()
    with st.form("job_referral_form"):
        heading(f'Refer a candidate for {job["job_title"]}')
        name = st.text_input("Candidate name *").strip()
        a, b = st.columns(2)
        phone = a.text_input("Candidate phone *").strip()
        email = b.text_input("Candidate email *").strip().lower()
        resume = st.file_uploader("Resume *", type=["pdf", "doc", "docx", "rtf", "odt", "txt", "jpg", "jpeg", "png"])
        consent = st.checkbox("I have the candidate's permission to share their contact details and resume with Germane Media LLC for this job.")
        submitted = st.form_submit_button("Submit referral", type="primary", width="stretch")
    if not submitted:
        return

    errors = []
    if not name:
        errors.append("Please enter the candidate's name.")
    if not phone:
        errors.append("Please enter the candidate's phone number.")
    if not re.fullmatch(r"[^@\s,;]+@[^@\s,;]+\.[^@\s,;]+", email):
        errors.append("Please enter a valid candidate email address.")
    if resume is None:
        errors.append("Please upload the candidate's resume.")
    if not consent:
        errors.append("Please confirm that you have the candidate's permission.")
    if not errors:
        try:
            if referral_already_exists(email, job["job_title"]):
                errors.append("This candidate has already been referred for this position.")
        except Exception as exc:
            errors.append(f"Earlier referrals could not be checked. Please try again. Details: {exc}")
    if errors:
        for error in errors:
            st.error(error)
        return

    referral_id = hr.new_id("REF")
    referral = {
        "referral_id": referral_id, "date": hr.now_ist().strftime("%d %b %Y, %I:%M %p"),
        "job_title": job["job_title"], "jd_link": job["jd_link"], "employee_name": ME.name, "employee_email": ME.email,
        "candidate_name": name, "candidate_phone": phone, "candidate_email": email,
        "resume_original_name": resume.name, "resume_type": resume.type, "resume_bytes": resume.getvalue(),
    }
    with st.spinner("Submitting referral..."):
        try:
            _, referral["resume_name"], referral["resume_url"] = upload_referral_resume(resume, name, job["job_title"], referral_id)
            save_job_referral(referral)
        except Exception as exc:
            st.error(f"The referral could not be saved. Please try again or contact HR. Details: {exc}")
            return
        try:
            send_job_referral_emails(referral)
            flash("Referral submitted. You, the candidate and HR have been emailed.")
        except Exception as exc:
            flash(f"Referral saved, but not every email was sent: {exc}", ":material/warning:")
    st.session_state.referral_success = {"referral_id": referral_id, "job_title": job["job_title"], "candidate_name": name}
    st.session_state.selected_referral_job = None
    st.rerun()


# ============================================================
# POLICY ASSISTANT
# ============================================================
@st.cache_resource(show_spinner=False)
def get_gemini():
    from google import genai
    return genai.Client(api_key=get_secret("GEMINI_API_KEY"))


@st.cache_resource(show_spinner=False)
def load_and_index_pdf(pdf_path):
    reader = PdfReader(pdf_path)
    return [{"page": i + 1, "text": p.extract_text() or ""} for i, p in enumerate(reader.pages)]


def query_policy_ai(prompt, conversation_history):
    history_context = ""
    for msg in conversation_history[-8:]:
        role = "Employee" if msg["role"] == "user" else "Assistant"
        history_context += f"{role}: {msg['content']}\n"

    pdf_pages = load_and_index_pdf(str(APP_DIR / POLICY_PDF))
    full_context = "\n\n".join(
        f"--- PAGE {p['page']} ---\n{p['text']}" for p in pdf_pages
    )

    system_prompt = f"""
You are the official GM Policy Assistant for Germane Media LLC.

Your ONLY source of policy information is the Germane Media LLC Employee Policy Handbook below.
Do not use general HR knowledge, internet information, assumptions, or outside sources.

1. Answer strictly from the handbook.
2. Do not invent policy.
3. If the question cannot be answered from the handbook, respond exactly:
"I couldn't find a specific provision covering this in the Germane Media LLC Employee Policy Handbook. I recommend contacting HR directly for clarification."
4. ALWAYS provide page citations.
5. If multiple pages support the answer, cite all relevant pages.
6. Keep answers professional, concise and easy to understand.
7. Reproduce policy numbers, dates and amounts accurately.

POLICY HANDBOOK
{full_context}

CONVERSATION HISTORY
{history_context}

EMPLOYEE QUESTION
{prompt}

ANSWER
"""
    try:
        response = get_gemini().models.generate_content(
            model=GEMINI_MODEL,
            contents=system_prompt
        )
        if response and response.text:
            return response.text.strip()
        raise RuntimeError("Gemini returned an empty response.")
    except Exception as e:
        raise RuntimeError(f"AI Assistant is currently unavailable. Please contact HR. Technical details: {e}")

def send_transcript_to_hr():
    transcript = "\n\n".join(("EMPLOYEE" if m["role"] == "user" else "GM POLICY ASSISTANT") + ":\n" + m["content"]
                             for m in st.session_state.messages)
    mailer = get_mailer()
    failed = mailer.send([mailer.build(HR_EMAIL, f"HR Assistance Required - {ME.name}",
                                       f"Employee: {ME.name}\nEmail: {ME.email}\n\nConversation:\n{transcript}", reply_to=ME.email)])
    if failed:
        raise RuntimeError(failed[0][1])


def policy_page():
    page_header("Policy assistant", "Answers from the employee handbook, with page references.")
    pdf = APP_DIR / POLICY_PDF
    if not pdf.exists():
        st.error(f"The policy handbook is missing. Upload {POLICY_PDF} next to app.py in GitHub.")
        return
    if not get_secret("GEMINI_API_KEY"):
        st.error("GEMINI_API_KEY is missing from Streamlit Secrets.")
        return

    messages = st.session_state.setdefault("messages", [])
    question = st.chat_input("Ask a policy question")
    main, side = st.columns([2.6, 1], gap="medium")
    with side:
        with card("ask"):
            heading("Suggested questions")
            for q in ("How many leaves do I get per month?", "When am I eligible for appraisal consideration?",
                      "What is the reimbursement process?", "What is the timeline for FNF settlement?"):
                if st.button(q, key=f"suggested_{q}", width="stretch"):
                    question = q
        with card("talk"):
            heading("Talk to HR", "Book a confidential 15-minute discussion or send a message.")
            st.link_button("Schedule a discussion", HR_BOOKING_URL, icon=":material/event:", width="stretch")
            st.link_button("Message HR on Google Chat", DIRECT_GOOGLE_CHAT_HR, icon=":material/chat:", width="stretch")
    with main:
        if not messages and not question:
            st.html('<div class="panel"><div class="hd">Ask anything about company policy</div><div class="empty">For example leave, attendance, '
                    'reimbursements, appraisals or settlement.</div><div class="sub">Your chat is linked to your employee account. HR may access '
                    'transcripts for support and policy administration.</div></div>')
        for idx, message in enumerate(messages):
            with st.chat_message(message["role"]):
                st.markdown(message["content"])
                if message["role"] == "assistant":
                    a, b, _ = st.columns([1, 1, 1.4])
                    if a.button("Helpful", key=f"sat_{idx}", icon=":material/thumb_up:", width="stretch"):
                        st.toast("Thank you for your feedback.")
                    if b.button("Not helpful", key=f"notsat_{idx}", icon=":material/thumb_down:", width="stretch"):
                        st.session_state.unsatisfied_msg_idx = idx
                    if st.session_state.get("unsatisfied_msg_idx") == idx:
                        st.warning("Sorry this did not answer your question. HR can help you directly.")
                        x, y = st.columns(2)
                        if x.button("Send this chat to HR", key=f"sendhr_{idx}", width="stretch"):
                            try:
                                send_transcript_to_hr()
                                st.success("Your conversation has been sent to HR.")
                            except Exception as exc:
                                st.error(f"HR could not be emailed: {exc}")
                        y.link_button("Schedule HR call", HR_BOOKING_URL, width="stretch")
        if question:
            st.session_state.unsatisfied_msg_idx = None
            with st.chat_message("user"):
                st.markdown(question)
            try:
                with st.chat_message("assistant"), st.spinner("Searching the policy handbook..."):
                    answer = query_policy_ai(question, messages)
            except Exception as exc:
                st.error(str(exc))
                return
            messages += [{"role": "user", "content": question}, {"role": "assistant", "content": answer + (
                "\n\n---\n*Answers are derived from the Germane Media LLC Policy Handbook. "
                "Employment Agreement terms prevail where applicable.*")}]
            st.rerun()


# ============================================================
# LOGIN
# ============================================================
LOGIN_ART = APP_DIR / "login"

# The network from the logo: corners and dots in the logo's own coordinates
NETWORK_LINES = ("658,477 790,454 879,533 930,692 735,692", "658,477 879,533", "790,454 735,692", "658,477 735,692", "645,601 774,509 602,763",
                 "735,692 879,533 742,789", "590,547 735,692", "602,763 571,655 590,547", "571,655 645,601", "735,692 602,763 742,789 735,692")
NETWORK_DOTS = ((774, 509), (879, 533), (645, 601), (735, 692), (602, 763), (742, 789))

# The same idea on the left: what the portal does, joined up. (x, y, label, label position)
SERVICES = ((70, 60, "Attendance", "above"), (285, 34, "Time off", "above"), (180, 178, "Policies", "below"),
            (430, 142, "Reimbursements", "below"), (560, 40, "Referrals", "above"))
SERVICE_LINES = ("70,60 285,34 560,40 430,142 180,178 70,60", "285,34 430,142", "285,34 180,178", "430,142 820,150", "560,40 820,150")


def network_svg(box, paths, dots, line, dot, width, radius, delay):
    """The network as an image that draws itself. st.html removes inline SVG, so it goes in an <img>."""
    lines = "".join(f'<polyline pathLength="1" points="{p}"/>' for p in paths)
    circles = "".join(f'<circle cx="{x}" cy="{y}" r="{radius}"/>' for x, y in dots)
    svg = f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="{box}"><style>
polyline {{ fill:none; stroke:{line}; stroke-width:{width}; stroke-linejoin:round; stroke-linecap:round; stroke-dasharray:1; animation:d 1.5s {delay}s both ease-out; }}
circle {{ fill:{dot}; animation:i .5s {delay + 1}s both; }}
@keyframes d {{ from {{ stroke-dashoffset:1; }} to {{ stroke-dashoffset:0; }} }}
@keyframes i {{ from {{ opacity:0; }} to {{ opacity:1; }} }}
@media (prefers-reduced-motion:reduce) {{ * {{ animation:none !important; }} }}
</style>{lines}{circles}</svg>"""
    return "data:image/svg+xml;base64," + base64.b64encode(svg.encode()).decode()


@st.cache_data(show_spinner=False)
def login_art(name):
    kind = "font/woff2" if name.endswith("woff2") else "image/png"
    return f"data:{kind};base64,{base64.b64encode((LOGIN_ART / name).read_bytes()).decode()}"


LOGIN_CSS = """
<style>
@font-face { font-family:"Login Serif"; src:url(FONT) format("woff2"); font-weight:500; }
@property --sweep { syntax:"\\3c angle\\3e "; inherits:false; initial-value:360deg; }
[data-testid="stSidebar"], [data-testid="stSidebarCollapsedControl"], [data-testid="stToolbarActions"] { display:none; }
.stApp { background:radial-gradient(90vw 90vw at 78% 45%, #3b4470 0%, #262a40 48%, #191c2d 100%); overflow-x:hidden; }
[data-testid="stMainBlockContainer"] { max-width:1480px; min-height:100vh; padding:24px clamp(20px, 4.5vw, 80px); display:flex; flex-direction:column; justify-content:center; }
[data-testid="stMainBlockContainer"] > * { flex:0 0 auto !important; height:auto !important; }
.lg-date { color:#aab2d0; font-size:16px; }
.lg-hi { font-family:"Login Serif", Georgia, serif; font-weight:500; color:#fff; font-size:clamp(40px, 4.6vw, 70px); line-height:1.06; letter-spacing:-.015em; margin:12px 0 20px; }
.lg-say { color:#d3d8ea; font-size:18px; line-height:1.6; max-width:31em; }
.lg-map { position:relative; width:100%; max-width:640px; aspect-ratio:640/220; margin-top:48px; }
.lg-map img { position:absolute; left:0; top:0; width:128.125%; max-width:none; }
.lg-map span { position:absolute; transform:translate(-50%, -50%); color:#fff; font-size:16px; font-weight:600; white-space:nowrap; animation:lg-in .6s 1.6s both; }
.st-key-login_disc { position:relative; width:min(100%, 82vh, 660px); aspect-ratio:1; margin:0 auto; container-type:inline-size; border-radius:50%; background:#fff;
                     display:flex; flex-direction:column; align-items:center; justify-content:center; gap:0; box-shadow:0 30px 90px rgba(8,10,22,.45); }
.st-key-login_disc::before { content:""; position:absolute; inset:2.5%; background:url(RING) center/contain no-repeat; pointer-events:none;
                     -webkit-mask-image:conic-gradient(from 25deg, #000 var(--sweep), transparent var(--sweep));
                     mask-image:conic-gradient(from 25deg, #000 var(--sweep), transparent var(--sweep)); animation:lg-paint 1.7s cubic-bezier(.5,0,.2,1) both; }
.st-key-login_disc > div { width:auto; position:relative; }
.lg-mark { display:flex; flex-direction:column; align-items:center; }
.lg-mark img.net { width:19cqw; }
.lg-mark img.word { width:32cqw; margin:1.6cqw 0 3cqw; }
.st-key-login_disc button { min-height:max(42px, 7.4cqw); padding:0 max(18px, 4.6cqw); border-radius:30px; }
.st-key-login_disc button p { font-size:16px; font-weight:600; }
.lg-note { color:#d3d8ea; font-size:15px; text-align:center; margin-top:4px; }
@keyframes lg-paint { from { --sweep:0deg; } to { --sweep:360deg; } }
@keyframes lg-in { from { opacity:0; } to { opacity:1; } }
@media (max-width:1000px) { .lg-map { display:none; } .st-key-login_disc button { padding:0 14px; } }
@media (max-width:640px) {
  [data-testid="stMainBlockContainer"] { padding:28px 16px; justify-content:flex-start; }
  .lg-hi { margin:8px 0 12px; } .lg-say { font-size:16px; }
  .st-key-login_disc { width:min(100%, 420px); } .st-key-login_disc button p { font-size:15px; }
}
@media (prefers-reduced-motion:reduce) { .st-key-login_disc::before, .lg-map span { animation:none !important; } }
</style>"""


def login_page():
    now = hr.now_ist()
    greeting = "Good morning" if now.hour < 12 else "Good afternoon" if now.hour < 17 else "Good evening"
    st.html(LOGIN_CSS.replace("FONT", login_art("spectral.woff2")).replace("RING", login_art("ring.png")))
    left, right = st.columns([1.08, 1], gap="large", vertical_alignment="center")
    labels = "".join(f'<span style="left:{x / 6.4:.1f}%;top:{(y - 27 if side == "above" else y + 29) / 2.2:.1f}%">{label}</span>'
                     for x, y, label, side in SERVICES)
    network = network_svg("0 0 820 220", SERVICE_LINES, [s[:2] for s in SERVICES], "#7f8ab8", "#ffffff", 1.8, 7.5, .5)
    left.html(f'<div class="lg-date">{now:%A}, {now.day} {now:%B}</div><div class="lg-hi" role="heading" aria-level="1">{greeting}, team.</div>'
              '<div class="lg-say">Welcome to the Germane Media HR Portal. Start your day, plan time off, claim expenses and find '
              'company policies in one place.</div>'
              f'<div class="lg-map"><img src="{network}" alt="">{labels}</div>')
    with right, st.container(key="login_disc"):
        mark = network_svg("545 434 400 385", NETWORK_LINES, NETWORK_DOTS, "#262626", "#0f6cbd", 9, 20, .7)
        st.html(f'<div class="lg-mark"><img class="net" src="{mark}" alt="">'
                f'<img class="word" src="{login_art("wordmark.png")}" alt="Germane Media, Psychology of Advertising"></div>')
        if st.button("Sign in with Google", type="primary", icon=":material/login:"):
            st.login()
    right.html(f'<div class="lg-note">Use your {COMPANY_DOMAIN} Google account</div>')


if not st.user.is_logged_in:
    login_page()
    st.stop()

# ============================================================
# SIGNED-IN USER
# ============================================================
user_email = hr.norm_email(st.user.get("email"))
if not hr.is_company_email(user_email) or st.user.get("email_verified") is False:
    st.error("Access denied. This portal is only for Germane Media LLC employees.")
    if st.button("Sign out"):
        st.logout()
    st.stop()

ME = hr.Employee(user_email, st.user.get("name") or user_email.split("@")[0])
IS_HR = user_email == HR_EMAIL
IS_VIEWER = False  # management: sees every employee, changes nothing
APPROVER = IS_HR
try:
    _data = load_data()
    ME = _data.by_email.get(user_email, ME)
    IS_HR = user_email in _data.admins
    IS_VIEWER = not IS_HR and user_email in _data.viewers
    APPROVER = can_approve(_data)
except Exception:
    pass  # each page explains the problem; the chatbot and other services still work

if not ME.active and not (IS_HR or IS_VIEWER):
    st.error("Your employee record is marked inactive. Please contact HR.")
    if st.button("Sign out"):
        st.logout()
    st.stop()

# ============================================================
# NAVIGATION
# ============================================================
PAGES = {
    "home": st.Page(home_page, title="Home", icon=":material/home:", default=True),
    "time_off": st.Page(time_off_page, title="Time off", icon=":material/beach_access:", url_path="time-off"),
    "profile": st.Page(profile_page, title="My profile", icon=":material/account_circle:", url_path="profile"),
    "attendance": st.Page(attendance_page, title="Attendance", icon=":material/schedule:", url_path="attendance"),
    "team": st.Page(team_page, title="Team", icon=":material/groups:", url_path="team"),
    "announcements": st.Page(announcements_page, title="Announcements", icon=":material/campaign:", url_path="announcements"),
    "policy": st.Page(policy_page, title="Policy assistant", icon=":material/menu_book:", url_path="policy"),
    "reimbursements": st.Page(reimbursement_page, title="Reimbursements", icon=":material/receipt_long:", url_path="reimbursements"),
    "referrals": st.Page(job_referral_page, title="Job referrals", icon=":material/person_search:", url_path="referrals"),
}
menu = {"My space": [PAGES[k] for k in ("home", "profile", "time_off", "attendance", "team", "announcements")],
        "Services": [PAGES[k] for k in ("policy", "reimbursements", "referrals")]}
if APPROVER or IS_HR:
    PAGES["approvals"] = st.Page(approvals_page, title="Approvals", icon=":material/task_alt:", url_path="approvals")
    menu["My space"].insert(4, PAGES["approvals"])
if IS_HR or IS_VIEWER:
    menu["HR admin" if IS_HR else "Management"] = [
        st.Page(employees_page, title="Employees", icon=":material/badge:", url_path="employees"),
        st.Page(onboarding_page, title="Onboarding and exit", icon=":material/checklist:", url_path="onboarding"),
        st.Page(reports_page, title="Reports", icon=":material/bar_chart:", url_path="reports"),
        st.Page(activity_page, title="Activity log", icon=":material/history:", url_path="activity"),
    ] + ([st.Page(settings_page, title="Settings", icon=":material/settings:", url_path="settings")] if IS_HR else [])
page = st.navigation(menu, expanded=True)

with st.sidebar:
    st.markdown(f"**{ME.name}**  \n{ME.email}" + ("  \nHR admin" if IS_HR else "  \nManagement" if IS_VIEWER else ""))
    st.link_button("Message HR", DIRECT_GOOGLE_CHAT_HR, icon=":material/chat:", width="stretch")
    if st.button("Sign out", icon=":material/logout:", width="stretch"):
        st.session_state.clear()
        st.logout()

_now = hr.now_ist()
if _now.hour >= hr.WISHES_FROM_HOUR:
    try:
        start_scheduled_emails(f"{_now.date()} {'evening' if _now.hour >= hr.MONTH_END_HOUR else 'morning'}")
    except Exception as exc:
        print(f"Automatic emails could not start: {exc}")

show_flash()
page.run()
