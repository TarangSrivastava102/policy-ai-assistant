"""Germane Media HR Portal: rules, Google Sheets storage and emails.

This file has no Streamlit code, so the portal (app.py) and the scheduled job
(daily_emails.py) share exactly the same leave, attendance and email logic.
"""
import calendar
import re
import smtplib
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from datetime import time as dtime
from email.message import EmailMessage
from email.utils import formataddr
from html import escape
from zoneinfo import ZoneInfo

# ============================================================
# CONFIGURATION
# ============================================================
COMPANY_NAME = "Germane Media LLC"
COMPANY_DOMAIN = "thegermanemedia.com"
HR_EMAIL = "tarang@thegermanemedia.com"
TZ = ZoneInfo("Asia/Kolkata")
ATTENDANCE_SHEET_ID = "1OfTbAYd2GczY5frwDLUPrBOaB1EfXoguhEdK6d5v2jA"

FULL_TIME, INTERN, CONSULTANT = "Full-Time", "Intern", "Consultant"
EMPLOYMENT_TYPES = [FULL_TIME, INTERN, CONSULTANT]

# Leave policy
FULL_TIME_RATE = 1.5        # paid leaves per completed month
PROBATION_RATE = 1.0        # paid leaves per completed month during probation
INTERN_RATE = 1.0
PROBATION_MONTHS = 3
CARRY_FORWARD_SHARE = 0.30  # of the annual entitlement, applied each work anniversary
SAME_DAY_CUTOFF = dtime(10, 0)  # later than this on the day of leave = automatic LOP

# Attendance policy
GRACE_MINUTES = 15
FULL_DAY_MINUTES = 9 * 60   # includes the 1-hour lunch break
DEFAULT_SHIFT = (dtime(10, 0), dtime(19, 0))
SHIFTS_BY_TEAM = {"content acquisition": (dtime(10, 30), dtime(19, 30))}

DEPARTMENTS = ["Ad Operations", "Content Acquisition", "Technology", "Sales",
               "Marketing", "Design", "HR", "Founder's Office"]

CASUAL, COMP_OFF = "Casual Leave", "Compensatory Off"
PLANNED, URGENT, MEDICAL = "Planned", "Urgent", "Medical Emergency"
PENDING, APPROVED, REJECTED, CANCELLED = "Pending", "Approved", "Rejected", "Cancelled"

# Emails to the whole team never go out before this hour (India time).
WISHES_FROM_HOUR = 8

# ============================================================
# SHEET LAYOUT
# The first columns of the three original tabs are unchanged. New columns are
# only ever added on the right, so existing data stays where it is.
# ============================================================
DAILY, CORRECTIONS, DIRECTORY = "Daily Attendance", "Correction Requests", "Employee Directory"
LEAVES, COMP_REQUESTS, HOLIDAYS = "Leave Requests", "Comp-Off Requests", "Holidays"
ANNOUNCEMENTS, SETTINGS, EMAIL_LOG = "Announcements", "Settings", "Email Log"

SCHEMA = {
    DAILY: ["Employee Email", "Employee Name", "Date", "Check In", "Check Out",
            "Break Start", "Break End", "Status", "Last Updated", "Break Minutes"],
    CORRECTIONS: ["Request ID", "Employee Email", "Employee Name", "Attendance Date",
                  "Requested Check In", "Requested Check Out", "Reason", "Status",
                  "Approver Email", "Submitted At", "Decision", "Decided At"],
    DIRECTORY: ["Employee Email", "Employee Name", "Manager Email", "Active",
                "Employee ID", "Department", "Designation", "Employment Type",
                "Date of Joining", "Date of Birth", "Phone", "Confirmation Date",
                "Opening Leave Balance", "Opening Balance Date"],
    LEAVES: ["Request ID", "Employee Email", "Employee Name", "Leave Type", "Applied As",
             "From", "To", "Session", "Days", "Reason", "Document", "Status",
             "Approver Email", "Submitted At", "Policy Notes", "Auto LOP",
             "Paid Days", "LOP Days", "Decision By", "Decided At", "Decision Note"],
    COMP_REQUESTS: ["Request ID", "Employee Email", "Employee Name", "Work Date", "Reason",
                    "Status", "Approver Email", "Submitted At", "Decision By", "Decided At"],
    HOLIDAYS: ["Date", "Holiday"],
    ANNOUNCEMENTS: ["Announcement ID", "Title", "Category", "Message", "Posted By",
                    "Posted At", "Emailed To"],
    SETTINGS: ["Key", "Value"],
    EMAIL_LOG: ["Key", "Type", "Subject", "Status", "Sent To", "Time", "Token"],
}

# Starting holiday list, taken from the company's Zoho People calendar.
STARTING_HOLIDAYS = [
    ("2026-08-15", "Independence Day"), ("2026-09-04", "Janmashtami"),
    ("2026-09-14", "Ganesh Chaturthi"), ("2026-10-02", "Gandhi Jayanti"),
    ("2026-10-20", "Dussehra"), ("2026-11-09", "Diwali (Deepavali)"),
    ("2026-12-25", "Christmas Day"), ("2026-12-31", "New Year Eve"),
]

SET_NOTIFY = "Leave Notification Emails"
SET_ADMINS = "Additional HR Admin Emails"
SET_START = "Portal Start Date"


# ============================================================
# SMALL HELPERS
# ============================================================
def now_ist():
    return datetime.now(TZ).replace(tzinfo=None)


def norm_email(value):
    return str(value or "").strip().lower()


def is_company_email(value):
    return bool(re.fullmatch(r"[a-z0-9._%+'-]+@" + re.escape(COMPANY_DOMAIN), norm_email(value)))


def split_emails(value):
    return [e for e in (norm_email(x) for x in re.split(r"[,;\s]+", str(value or ""))) if e]


def parse_date(value):
    """Read a date from a sheet or an import. Day comes before month, as in India."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        pass
    text = re.sub(r"[ T]\d{1,2}:\d{2}(:\d{2})?.*$", "", text)
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y", "%d-%b-%Y",
                "%d %b %Y", "%d %B %Y", "%d-%B-%Y", "%d/%b/%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def parse_time(value):
    text = str(value or "").strip()
    for fmt in ("%H:%M:%S", "%H:%M", "%I:%M:%S %p", "%I:%M %p"):
        try:
            return datetime.strptime(text, fmt).time()
        except ValueError:
            continue
    return None


def to_float(value, default=0.0):
    try:
        return float(str(value).strip().replace(",", ""))
    except (TypeError, ValueError):
        return default


def fmt_days(value):
    """1.0 -> '1', 1.5 -> '1.5'"""
    return f"{round(float(value), 2):g}"


def days_text(value):
    return f"{fmt_days(value)} day" + ("" if 0 < float(value) <= 1 else "s")


def fmt_date(d, with_day=False):
    if not d:
        return "—"
    return d.strftime("%a, %d %b %Y" if with_day else "%d %b %Y")


def fmt_range(start, end):
    return fmt_date(start) if start == end else f"{fmt_date(start)} to {fmt_date(end)}"


def fmt_time(t):
    return t.strftime("%I:%M %p").lstrip("0") if t else "—"


def fmt_minutes(minutes):
    return f"{int(minutes) // 60}h {int(minutes) % 60:02d}m"


def add_months(d, months):
    total = d.year * 12 + d.month - 1 + months
    y, m = total // 12, total % 12 + 1
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def new_id(prefix):
    return f"{prefix}-{now_ist():%Y%m%d}-{uuid.uuid4().hex[:6].upper()}"


def stamp():
    return now_ist().strftime("%Y-%m-%d %H:%M:%S")


# ============================================================
# EMPLOYEES
# ============================================================
def employment_type(value):
    """Map Zoho or free-text values to one of the three policy types."""
    text = str(value or "").strip().lower()
    if not text:
        return ""
    if "intern" in text or "trainee" in text:
        return INTERN
    if "consult" in text or "contract" in text or "freelanc" in text:
        return CONSULTANT
    return FULL_TIME


@dataclass
class Employee:
    email: str
    name: str
    manager: str = ""
    active: bool = True
    emp_id: str = ""
    department: str = ""
    designation: str = ""
    type: str = ""
    joined: date | None = None
    born: date | None = None
    phone: str = ""
    confirmed_on: date | None = None
    opening: float | None = None
    opening_date: date | None = None

    @property
    def confirmation(self):
        if self.confirmed_on:
            return self.confirmed_on
        return add_months(self.joined, PROBATION_MONTHS) if self.joined else None

    def on_probation(self, day):
        return self.type == FULL_TIME and bool(self.joined) and day < self.confirmation

    @property
    def shift(self):
        team = self.department.lower()
        for key, hours in SHIFTS_BY_TEAM.items():
            if key in team:
                return hours
        return DEFAULT_SHIFT

    @property
    def missing(self):
        gaps = []
        if not self.type:
            gaps.append("employment type")
        if not self.joined:
            gaps.append("date of joining")
        return gaps


def employee_from_row(row):
    opening = str(row.get("Opening Leave Balance", "")).strip()
    opening_date = parse_date(row.get("Opening Balance Date"))
    has_opening = opening != "" and opening_date is not None
    return Employee(
        email=norm_email(row.get("Employee Email")),
        name=str(row.get("Employee Name", "")).strip() or norm_email(row.get("Employee Email")).split("@")[0],
        manager=norm_email(row.get("Manager Email")),
        active=str(row.get("Active", "")).strip().lower() not in ("no", "false", "inactive", "0"),
        emp_id=str(row.get("Employee ID", "")).strip(),
        department=str(row.get("Department", "")).strip(),
        designation=str(row.get("Designation", "")).strip(),
        type=employment_type(row.get("Employment Type")),
        joined=parse_date(row.get("Date of Joining")),
        born=parse_date(row.get("Date of Birth")),
        phone=str(row.get("Phone", "")).strip(),
        confirmed_on=parse_date(row.get("Confirmation Date")),
        opening=to_float(opening) if has_opening else None,
        opening_date=opening_date if has_opening else None,
    )


def occurs_on(original, day):
    """True on the yearly return of a date. 29 February is marked on 28 February."""
    if not original or original >= day:
        return False
    if (original.month, original.day) == (day.month, day.day):
        return True
    return ((original.month, original.day) == (2, 29) and (day.month, day.day) == (2, 28)
            and not calendar.isleap(day.year))


def next_occurrence(original, day):
    for offset in range(0, 367):
        candidate = day + timedelta(days=offset)
        if occurs_on(original, candidate):
            return candidate
    return None


def celebrations(employees, day):
    birthdays = [e for e in employees if e.active and occurs_on(e.born, day)]
    anniversaries = [(e, day.year - e.joined.year) for e in employees
                     if e.active and occurs_on(e.joined, day)]
    return birthdays, anniversaries


# ============================================================
# LEAVE RULES
# ============================================================
@dataclass
class Leave:
    id: str
    email: str
    name: str
    kind: str
    applied_as: str
    start: date
    end: date
    session: str
    days: float
    reason: str
    status: str
    approver: str
    submitted: str = ""
    notes: str = ""
    auto_lop: bool = False
    paid: float = 0.0
    lop: float = 0.0
    document: str = ""
    decided_by: str = ""
    decision_note: str = ""


def leave_from_row(row):
    start, end = parse_date(row.get("From")), parse_date(row.get("To"))
    if not start or not end:
        return None
    return Leave(
        id=str(row.get("Request ID", "")), email=norm_email(row.get("Employee Email")),
        name=str(row.get("Employee Name", "")), kind=str(row.get("Leave Type", "")) or CASUAL,
        applied_as=str(row.get("Applied As", "")), start=start, end=end,
        session=str(row.get("Session", "")) or "Full day", days=to_float(row.get("Days")),
        reason=str(row.get("Reason", "")), status=str(row.get("Status", "")).strip().title(),
        approver=norm_email(row.get("Approver Email")), submitted=str(row.get("Submitted At", "")),
        notes=str(row.get("Policy Notes", "")),
        auto_lop=str(row.get("Auto LOP", "")).strip().lower() in ("yes", "true"),
        paid=to_float(row.get("Paid Days")), lop=to_float(row.get("LOP Days")),
        document=str(row.get("Document", "")), decided_by=str(row.get("Decision By", "")),
        decision_note=str(row.get("Decision Note", "")),
    )


def is_working_day(day, holidays):
    return day.weekday() < 5 and day not in holidays


def working_days(start, end, holidays):
    return [start + timedelta(days=i) for i in range((end - start).days + 1)
            if is_working_day(start + timedelta(days=i), holidays)]


def count_leave_days(start, end, session, holidays):
    total = len(working_days(start, end, holidays))
    return 0.5 if total and start == end and session != "Full day" else float(total)


def leave_on(leave, day, holidays):
    """(share of the day on leave, share of the day that is paid)"""
    if not leave.start <= day <= leave.end or not is_working_day(day, holidays):
        return 0.0, 0.0
    share = 0.5 if leave.start == leave.end and leave.session != "Full day" else 1.0
    before = len(working_days(leave.start, day - timedelta(days=1), holidays)) if day > leave.start else 0
    return share, max(0.0, min(share, leave.paid - before))


def leave_ledger(emp, leaves, as_of, portal_start):
    """Every credit and debit on the casual leave balance up to `as_of`.

    * One credit on completing each month of service, counted from the joining date.
    * Probation months credit 1. On confirmation the extra 0.5 for each probation
      month is credited, which gives the policy's own figures (4 months = 6 leaves,
      5 months = 7.5 leaves).
    * On each work anniversary the balance becomes the lower of the unused balance
      and 30% of the annual entitlement.
    * An opening balance from HR replaces everything before its date.
    """
    if not emp.joined or emp.type not in (FULL_TIME, INTERN):
        return []

    if emp.opening is not None:
        base, balance = emp.opening_date, float(emp.opening)
        entries = [(base, "Opening balance", balance, balance)]
        counts = lambda d: d >= base
    elif emp.joined >= portal_start:
        base, balance, entries = emp.joined, 0.0, []
        counts = lambda d: d > base
    else:
        # Joined before the portal and no opening balance yet: start at the current
        # leave year with nothing carried in.
        years = portal_start.year - emp.joined.year
        base = add_months(emp.joined, 12 * years)
        if base > portal_start:
            base = add_months(emp.joined, 12 * (years - 1))
        balance, entries = 0.0, []
        counts = lambda d: d > base

    rate = FULL_TIME_RATE if emp.type == FULL_TIME else INTERN_RATE
    events, probation_credits, month = [], 0, 1
    while (due := add_months(emp.joined, month)) <= as_of:
        if emp.type == FULL_TIME and due <= emp.confirmation:
            probation_credits += 1
            credit, label = PROBATION_RATE, "Monthly credit (probation)"
        else:
            credit, label = rate, "Monthly credit"
        if counts(due):
            events.append((due, 0, label, credit))
            if month % 12 == 0:
                events.append((due, 2, "Carry forward limit", None))
        month += 1
    if emp.type == FULL_TIME and emp.confirmation <= as_of and counts(emp.confirmation):
        top_up = probation_credits * (FULL_TIME_RATE - PROBATION_RATE)
        if top_up:
            events.append((emp.confirmation, 1, "Confirmation credit", top_up))
    for lv in leaves:
        if (lv.email == emp.email and lv.status == APPROVED and lv.kind == CASUAL and lv.paid
                and lv.start <= as_of and (lv.start >= base)):
            events.append((lv.start, 3, f"Leave {fmt_range(lv.start, lv.end)}", -lv.paid))

    for day, _, label, change in sorted(events, key=lambda e: (e[0], e[1])):
        if change is None:
            cap = round(CARRY_FORWARD_SHARE * 12 * rate, 2)
            change = min(balance, cap) - balance
            if abs(change) < 0.001:
                continue
        balance = round(balance + change, 2)
        entries.append((day, label, round(change, 2), balance))
    return entries


def leave_balance(emp, leaves, as_of, portal_start):
    entries = leave_ledger(emp, leaves, as_of, portal_start)
    return entries[-1][3] if entries else 0.0


def comp_off_credits(email, comp_requests, daily_rows, as_of):
    """Approved weekend or holiday work counts only when that day has a punch-in."""
    punched = {parse_date(r.get("Date")) for r in daily_rows
               if norm_email(r.get("Employee Email")) == email and str(r.get("Check In", "")).strip()}
    days = {parse_date(r.get("Work Date")) for r in comp_requests
            if norm_email(r.get("Employee Email")) == email and r.get("Status") == APPROVED}
    return float(len([d for d in days if d and d <= as_of and d in punched]))


def comp_off_balance(email, comp_requests, daily_rows, leaves, as_of):
    used = sum(lv.paid for lv in leaves
               if lv.email == email and lv.kind == COMP_OFF and lv.status == APPROVED)
    return comp_off_credits(email, comp_requests, daily_rows, as_of) - used


def split_paid_lop(emp, leaves, kind, start, days, portal_start, comp_balance=0.0):
    """How many of the requested days are paid, and how many are LOP.

    The paid part can never push the balance below zero, on this date or on the
    date of any leave that is already approved later on.
    """
    if kind == COMP_OFF:
        paid = min(days, max(0.0, comp_balance))
        return paid, days - paid
    if not emp.joined or emp.type not in (FULL_TIME, INTERN):
        return 0.0, days
    horizon = max([start] + [lv.start for lv in leaves
                             if lv.email == emp.email and lv.status == APPROVED])
    paid = days
    while paid > 0:
        trial = Leave("trial", emp.email, emp.name, CASUAL, "", start, start, "", days, "",
                      APPROVED, "", paid=paid)
        entries = leave_ledger(emp, list(leaves) + [trial], horizon, portal_start)
        if all(bal >= 0 for day, _, _, bal in entries if day >= start):
            break
        paid -= 0.5
    paid = max(0.0, paid)
    return paid, days - paid


def check_notice(applied_as, start, days, now):
    """Compare a request with the notice policy. Returns (notes, automatic LOP)."""
    if applied_as == MEDICAL:
        return ["Medical emergency: no notice needed. Supporting documents may be requested."], False
    if now > datetime.combine(start, SAME_DAY_CUTOFF):
        return ["Submitted after 10:00 AM on the day of leave, so it is automatically LOP."], True
    today = now.date()
    if applied_as == URGENT:
        if start <= today:
            return ["Urgent leave needs to be submitted at least one day before."], False
        return [], False
    if days >= 5:
        needed, label = add_months(today, 1), "1 month"
    elif days > 2:
        needed, label = today + timedelta(days=14), "2 weeks"
    else:
        needed, label = today + timedelta(days=7), "1 week"
    if start < needed:
        return [f"Short notice: planned leave of {days_text(days)} needs {label} of notice. "
                "It may be rejected or treated as LOP."], False
    return [], False


def overlapping(leaves, email, start, end):
    return [lv for lv in leaves if lv.email == email and lv.status in (PENDING, APPROVED)
            and lv.start <= end and start <= lv.end]


# ============================================================
# ATTENDANCE RULES
# ============================================================
def break_minutes(row, now=None):
    """Total break time. Older rows have only one start and end time."""
    recorded = str(row.get("Break Minutes", "")).strip()
    start, end = parse_time(row.get("Break Start")), parse_time(row.get("Break End"))
    total = to_float(recorded) if recorded else 0.0
    if not recorded and start and end:
        total += max(0, _gap(start, end))
    if start and not end and now is not None:
        total += max(0, _gap(start, now.time()))
    return total


def _gap(a, b):
    return ((b.hour * 60 + b.minute + b.second / 60) - (a.hour * 60 + a.minute + a.second / 60))


def span_minutes(row, now=None):
    """Check-in to check-out (or to now), including breaks."""
    start = parse_time(row.get("Check In"))
    end = parse_time(row.get("Check Out")) or (now.time() if now else None)
    if not start or not end:
        return 0
    gap = _gap(start, end)
    return gap if gap >= 0 else gap + 24 * 60


def attendance_flags(emp, row, day, today):
    """Policy points for one day's punches."""
    start, end = parse_time(row.get("Check In")), parse_time(row.get("Check Out"))
    if not start:
        return []
    shift_in, shift_out = emp.shift
    flags = []
    # Whole minutes: 10:15:40 is still within a 10:15 limit.
    diff = (start.hour * 60 + start.minute) - (shift_in.hour * 60 + shift_in.minute)
    if diff > GRACE_MINUTES:
        flags.append("Late in")
    elif diff < -GRACE_MINUTES:
        flags.append("Early in")
    if end:
        span = span_minutes(row)
        if span < FULL_DAY_MINUTES - 1:
            flags.append("Short hours")
            if start <= end < shift_out:
                flags.append("Early out")
    elif day < today:
        flags.append("Missed check-out")
    return flags


@dataclass
class DayStatus:
    day: date
    label: str
    tone: str
    row: dict = field(default_factory=dict)
    flags: list = field(default_factory=list)
    leave: Leave | None = None
    leave_share: float = 0.0
    paid_share: float = 0.0


def day_status(emp, day, row, leaves, holidays, today):
    row = row or {}
    punched = bool(str(row.get("Check In", "")).strip())
    lv = next((x for x in leaves if x.email == emp.email and x.status == APPROVED
               and x.start <= day <= x.end), None)
    share, paid = leave_on(lv, day, holidays) if lv else (0.0, 0.0)
    result = DayStatus(day, "", "muted", row, [], lv if share else None, share, paid)
    if punched:
        result.label, result.tone = "Present", "good"
        if share:
            result.label = "Present, half-day leave"
        elif is_working_day(day, holidays):
            result.flags = attendance_flags(emp, row, day, today)
    elif share:
        result.label = ("Half-day leave" if share < 1 else "On leave") + ("" if paid >= share else " (LOP)")
        result.tone = "info"
    elif day in holidays:
        result.label, result.tone = holidays[day], "holiday"
    elif day.weekday() >= 5:
        result.label, result.tone = "Weekend", "weekend"
    elif emp.joined and day < emp.joined:
        result.label = "Not joined"
    elif day < today:
        result.label, result.tone = "Absent", "bad"
    elif day == today:
        result.label, result.tone = "Yet to check in", "bad"
    return result


def live_status(emp, row, leaves, holidays, today):
    """The In / Out / Break / Leave label shown beside a person."""
    row = row or {}
    if row.get("Check In"):
        if row.get("Check Out"):
            return "Out", "muted"
        if row.get("Break Start") and not row.get("Break End"):
            return "Break", "warn"
        return "In", "good"
    status = day_status(emp, today, row, leaves, holidays, today)
    if status.leave:
        return ("Half-day leave" if status.leave_share < 1 else "Leave"), "info"
    if status.tone == "holiday":
        return "Holiday", "holiday"
    if status.tone == "weekend":
        return "Weekend", "weekend"
    return "Yet to check in", "bad"


def monthly_report(employees, daily_by_key, leaves, holidays, year, month, today, tracked_from):
    first = date(year, month, 1)
    last = min(date(year, month, calendar.monthrange(year, month)[1]), today)
    rows = []
    for emp in employees:
        begin = max(first, tracked_from, emp.joined or first)
        out = {"Employee ID": emp.emp_id, "Employee": emp.name, "Email": emp.email,
               "Department": emp.department, "Manager Email": emp.manager, "Working Days": 0,
               "Present": 0.0, "Paid Leave": 0.0, "LOP Leave": 0.0, "Absent": 0.0,
               "Total LOP": 0.0, "Late In": 0, "Early In": 0, "Early Out": 0,
               "Short Hours": 0, "Missed Check-out": 0, "Hours Worked": 0.0}
        for i in range((last - begin).days + 1):
            day = begin + timedelta(days=i)
            st = day_status(emp, day, daily_by_key.get((emp.email, day)), leaves, holidays, today)
            punched = st.tone == "good"
            if punched:
                out["Hours Worked"] += max(0, span_minutes(st.row) - break_minutes(st.row)) / 60
            if not is_working_day(day, holidays):
                continue
            if day == today and not punched and not st.leave:
                continue  # today is not over, so nobody is absent yet
            out["Working Days"] += 1
            out["Paid Leave"] += st.paid_share
            out["LOP Leave"] += st.leave_share - st.paid_share
            if punched:
                out["Present"] += 1 - st.leave_share
            elif day < today:
                out["Absent"] += 1 - st.leave_share
            for flag, column in (("Late in", "Late In"), ("Early in", "Early In"),
                                 ("Early out", "Early Out"), ("Short hours", "Short Hours"),
                                 ("Missed check-out", "Missed Check-out")):
                out[column] += flag in st.flags
        out["Total LOP"] = out["LOP Leave"] + out["Absent"]
        out["Hours Worked"] = round(out["Hours Worked"], 1)
        rows.append(out)
    return rows


# ============================================================
# IMPORT FROM ZOHO PEOPLE
# ============================================================
IMPORT_COLUMNS = {
    "Employee Email": ["employee email", "email address", "email id", "email", "work email", "official email"],
    "Employee ID": ["employee id", "emp id", "employeeid"],
    "Department": ["department"],
    "Designation": ["designation", "title", "job title"],
    "Employment Type": ["employment type", "employee type"],
    "Date of Joining": ["date of joining", "joining date", "doj", "dateofjoining"],
    "Date of Birth": ["date of birth", "birth date", "dob", "birthday"],
    "Phone": ["work phone number", "work phone", "personal mobile number", "mobile", "phone", "mobile phone"],
    "Manager Email": ["reporting manager email", "manager email", "reporting manager", "reporting to", "manager"],
    "Active": ["employee status", "active", "status"],
    "Confirmation Date": ["confirmation date", "date of confirmation"],
    "Opening Leave Balance": ["opening leave balance", "leave balance", "casual leave", "available"],
    "Opening Balance Date": ["opening balance date"],
}


def _cell(value):
    if value is None or value != value:  # NaN
        return ""
    if isinstance(value, (datetime, date)):
        return value.strftime("%Y-%m-%d")
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    text = str(value).strip()
    return "" if text in ("-", "nan", "NaT", "None") else text


def rows_from_import(records, existing_rows, today):
    """Turn a Zoho People export into Employee Directory rows. Returns (rows, warnings)."""
    rows, warnings, managers = [], [], {}
    for number, record in enumerate(records, start=2):
        clean = {str(k).strip().lower().replace("*", ""): _cell(v) for k, v in record.items()}
        row = {}
        for target, names in IMPORT_COLUMNS.items():
            value = next((clean[n] for n in names if clean.get(n)), "")
            if value:
                row[target] = value
        name = clean.get("employee name") or clean.get("full name") or clean.get("name") or \
            " ".join(x for x in (clean.get("first name"), clean.get("last name")) if x and x != ".")
        email = norm_email(row.get("Employee Email"))
        if not is_company_email(email):
            if any(clean.values()):
                warnings.append(f"Row {number} ({name or 'no name'}): skipped, no {COMPANY_DOMAIN} email.")
            continue
        row["Employee Email"] = email
        if name:
            row["Employee Name"] = " ".join(w.capitalize() if w.isupper() and len(w) > 2 else w for w in name.split())
        if "Employment Type" in row:
            row["Employment Type"] = employment_type(row["Employment Type"])
        for column in ("Date of Joining", "Date of Birth", "Confirmation Date", "Opening Balance Date"):
            if column in row:
                parsed = parse_date(row[column])
                if parsed:
                    row[column] = parsed.isoformat()
                else:
                    warnings.append(f"{name}: could not read {column} \"{row.pop(column)}\".")
        if "Opening Leave Balance" in row:
            row.setdefault("Opening Balance Date", today.isoformat())
        if "Active" in row:
            row["Active"] = "Yes" if row["Active"].lower() in ("active", "yes", "true", "1") else "No"
        managers[email] = row.pop("Manager Email", "")
        rows.append(row)

    people = {norm_email(r.get("Employee Email")): dict(r) for r in existing_rows}
    for row in rows:
        people.setdefault(row["Employee Email"], {}).update(row)
    simple = lambda s: re.sub(r"[^a-z0-9 ]", " ", str(s).lower()).split()
    for row in rows:
        raw = managers[row["Employee Email"]]
        if not raw:
            continue
        if is_company_email(raw):
            row["Manager Email"] = norm_email(raw)
            continue
        words = simple(raw)
        by_id = [e for e, p in people.items() if p.get("Employee ID") and
                 str(p["Employee ID"]).lower() in words]
        name_words = [w for w in words if not any(ch.isdigit() for ch in w)]
        by_name = [e for e, p in people.items() if name_words and simple(p.get("Employee Name", "")) == name_words]
        if not by_name:
            by_name = [e for e, p in people.items()
                       if name_words and set(name_words) <= set(simple(p.get("Employee Name", "")))]
        found = by_id if len(by_id) == 1 else by_name
        if len(found) == 1:
            row["Manager Email"] = found[0]
        else:
            warnings.append(f"{row.get('Employee Name', row['Employee Email'])}: reporting manager \"{raw}\" "
                            "was not matched. Set it in the employee's profile.")
    return rows, warnings


# ============================================================
# GOOGLE SHEETS STORAGE
# ============================================================
class SheetStore:
    """All portal data in one Google Sheet, read in a single request."""

    def __init__(self, client, sheet_id=ATTENDANCE_SHEET_ID):
        self.book = self._retry(lambda: client.open_by_key(sheet_id))
        self.url = self.book.url
        self._lock = threading.RLock()
        self._headers = {}
        self._prepare()

    @staticmethod
    def _retry(call, attempts=4):
        for attempt in range(attempts):
            try:
                return call()
            except Exception as exc:
                code = getattr(getattr(exc, "response", None), "status_code", None)
                if code not in (429, 500, 502, 503) or attempt == attempts - 1:
                    raise
                time.sleep(2 ** attempt * 2)

    def _prepare(self):
        self._tabs = {ws.title: ws for ws in self._retry(self.book.worksheets)}
        new = []
        for tab, headers in SCHEMA.items():
            if tab not in self._tabs:
                self._tabs[tab] = self.book.add_worksheet(title=tab, rows=1000, cols=len(headers))
                self._tabs[tab].update(range_name="A1", values=[headers])
                self._tabs[tab].freeze(rows=1)
                new.append(tab)
        current = self._read_values("1:1")
        for tab, headers in SCHEMA.items():
            have = [h.strip() for h in (current[tab][0] if current[tab] else [])]
            missing = [h for h in headers if h not in have]
            if missing:
                ws, width = self._tabs[tab], len(have) + len(missing)
                if ws.col_count < width:
                    ws.add_cols(width - ws.col_count)
                ws.update(range_name=f"{_column(len(have) + 1)}1", values=[missing])
        if HOLIDAYS in new:
            self.append_many(HOLIDAYS, [{"Date": d, "Holiday": n} for d, n in STARTING_HOLIDAYS])
        if SETTINGS in new:
            self.append_many(SETTINGS, [{"Key": SET_START, "Value": now_ist().date().isoformat()},
                                        {"Key": SET_NOTIFY, "Value": HR_EMAIL}])

    def _read_values(self, cells=None):
        ranges = [f"'{t}'" + (f"!{cells}" if cells else "") for t in SCHEMA]
        found = self._retry(lambda: self.book.values_batch_get(ranges))["valueRanges"]
        return {tab: part.get("values", []) for tab, part in zip(SCHEMA, found)}

    def read_all(self):
        data = {}
        for tab, values in self._read_values().items():
            headers = [h.strip() for h in values[0]] if values else []
            self._headers[tab] = headers
            rows = []
            for number, line in enumerate(values[1:], start=2):
                if any(str(c).strip() for c in line):
                    row = dict(zip(headers, list(line) + [""] * (len(headers) - len(line))))
                    row["_row"] = number
                    rows.append(row)
            data[tab] = rows
        return data

    def append_many(self, tab, rows):
        if not rows:
            return
        with self._lock:
            if tab not in self._headers:
                self.read_all()
            # RAW stops text typed by employees from running as a sheet formula.
            self._tabs[tab].append_rows(
                [[_plain(r.get(h, "")) for h in self._headers[tab]] for r in rows],
                value_input_option="RAW", table_range="A1")

    def append(self, tab, row):
        self.append_many(tab, [row])

    def update(self, tab, match, changes):
        """Change the first row matching every value in `match`. False if there is none."""
        with self._lock:
            row = find_row(self.read_all()[tab], match)
            if row is None:
                return False
            self._write(tab, [(row["_row"], changes)])
            return True

    def upsert(self, tab, key, rows):
        with self._lock:
            known = {norm_email(r.get(key)): r["_row"] for r in self.read_all()[tab]}
            self._write(tab, [(known[norm_email(r[key])], r) for r in rows if norm_email(r[key]) in known])
            self.append_many(tab, [r for r in rows if norm_email(r[key]) not in known])

    def delete(self, tab, match):
        with self._lock:
            row = find_row(self.read_all()[tab], match)
            if row:
                self._tabs[tab].delete_rows(row["_row"])

    def _write(self, tab, items):
        headers = self._headers[tab]
        cells = [{"range": f"{_column(headers.index(k) + 1)}{number}", "values": [[_plain(v)]]}
                 for number, changes in items for k, v in changes.items() if k in headers]
        if cells:
            self._tabs[tab].batch_update(cells, value_input_option="RAW")


def _column(number):
    letters = ""
    while number:
        number, rest = divmod(number - 1, 26)
        letters = chr(65 + rest) + letters
    return letters


def _plain(value):
    if value is None:
        return ""
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return value if isinstance(value, (int, float, str)) else str(value)


def find_row(rows, match):
    def same(row, key, want):
        have = str(row.get(key, "")).strip()
        if key == "Date" or key.endswith(" Date"):
            return parse_date(have) == parse_date(want)
        return have.lower() == str(want).strip().lower()
    return next((r for r in rows if all(same(r, k, v) for k, v in match.items())), None)


class Data:
    """Typed view of everything in the sheet."""

    def __init__(self, raw):
        self.raw = raw
        self.employees = [e for e in map(employee_from_row, raw[DIRECTORY]) if e.email]
        self.by_email = {e.email: e for e in self.employees}
        self.active = sorted((e for e in self.employees if e.active), key=lambda e: e.name.lower())
        self.leaves = [lv for lv in map(leave_from_row, raw[LEAVES]) if lv]
        self.holidays = {parse_date(r.get("Date")): str(r.get("Holiday", "")) or "Holiday"
                         for r in raw[HOLIDAYS] if parse_date(r.get("Date"))}
        self.daily = {}
        for row in raw[DAILY]:
            key = (norm_email(row.get("Employee Email")), parse_date(row.get("Date")))
            self.daily.setdefault(key, row)
        self.settings = {str(r.get("Key", "")).strip(): str(r.get("Value", "")).strip() for r in raw[SETTINGS]}
        self.portal_start = parse_date(self.settings.get(SET_START)) or now_ist().date()
        self.notify = split_emails(self.settings.get(SET_NOTIFY)) or [HR_EMAIL]
        self.admins = {HR_EMAIL} | {e for e in split_emails(self.settings.get(SET_ADMINS)) if is_company_email(e)}
        days = [d for (_, d) in self.daily if d]
        self.tracked_from = min([self.portal_start] + days)

    def balance(self, emp, as_of):
        return leave_balance(emp, self.leaves, as_of, self.portal_start)

    def comp_balance(self, emp, as_of):
        return comp_off_balance(emp.email, self.raw[COMP_REQUESTS], self.raw[DAILY], self.leaves, as_of)

    def split(self, emp, kind, start, days):
        return split_paid_lop(emp, self.leaves, kind, start, days, self.portal_start,
                              self.comp_balance(emp, start))

    def on_leave(self, day):
        found = []
        for lv in self.leaves:
            if lv.status == APPROVED and leave_on(lv, day, self.holidays)[0]:
                emp = self.by_email.get(lv.email)
                if emp is None or emp.active:
                    found.append((emp or Employee(lv.email, lv.name), lv))
        return sorted(found, key=lambda x: x[0].name.lower())

    def approver_for(self, emp):
        """The reporting manager, or HR when no valid manager is set."""
        if is_company_email(emp.manager) and emp.manager != emp.email:
            return emp.manager
        return HR_EMAIL

    def team_emails(self):
        return [e.email for e in self.active if is_company_email(e.email)]


# ============================================================
# EMAIL
# ============================================================
class Mailer:
    def __init__(self, address, password, host="smtp.gmail.com", port=587):
        self.address, self.password = str(address or "").strip(), str(password or "").strip()
        self.host, self.port = str(host or "smtp.gmail.com"), int(port or 587)

    @property
    def ready(self):
        return bool(self.address and self.password)

    def build(self, to, subject, text, html=None, sender="Germane Media HR", reply_to=None, attachments=()):
        msg = EmailMessage()
        msg["Subject"] = " ".join(str(subject).split())
        msg["From"] = formataddr((sender, self.address))
        msg["To"] = to if isinstance(to, str) else ", ".join(to)
        if reply_to:
            msg["Reply-To"] = reply_to
        msg.set_content(text)
        if html:
            msg.add_alternative(html, subtype="html")
        for name, mime, content in attachments:
            main, _, sub = (mime or "application/octet-stream").partition("/")
            msg.add_attachment(content, maintype=main, subtype=sub or "octet-stream", filename=name)
        return msg

    def send(self, messages):
        """Send over one connection. Returns [(recipient, error)] for any that failed."""
        if not self.ready:
            raise RuntimeError("SMTP_EMAIL / SMTP_PASSWORD is not configured.")
        failed = []
        server = None
        try:
            for msg in messages:
                try:
                    if server is None:
                        server = self._connect()
                    server.send_message(msg)
                except smtplib.SMTPAuthenticationError:
                    raise
                except (smtplib.SMTPServerDisconnected, OSError):
                    try:
                        server = self._connect()
                        server.send_message(msg)
                    except Exception as exc:
                        failed.append((msg["To"], str(exc)))
                        server = None
                except Exception as exc:
                    failed.append((msg["To"], str(exc)))
        finally:
            if server is not None:
                try:
                    server.quit()
                except Exception:
                    pass
        return failed

    def _connect(self):
        server = smtplib.SMTP(self.host, self.port, timeout=30)
        server.ehlo()
        server.starttls()
        server.ehlo()
        server.login(self.address, self.password)
        return server

    def send_to_each(self, recipients, subject, text, html, **kwargs):
        """One separate email per person, so nobody can reply-all to the company."""
        recipients = list(dict.fromkeys(recipients))
        failed = self.send([self.build(r, subject, text, html, **kwargs) for r in recipients])
        return len(recipients) - len(failed), failed


def paragraphs(text):
    blocks = [b.strip() for b in re.split(r"\n\s*\n", str(text).strip()) if b.strip()]
    return "".join('<p style="margin:0 0 14px;">' + escape(b).replace("\n", "<br>") + "</p>" for b in blocks)


def email_layout(kicker, title, body_html, accent="#0f6cbd", button=None, footer="Sent by the Germane Media HR Portal"):
    link = ""
    if button:
        link = (f'<div style="margin-top:22px;"><a href="{escape(button[1], quote=True)}" style="display:inline-block;'
                f'background:{accent};color:#ffffff;text-decoration:none;padding:11px 22px;border-radius:6px;'
                f'font-weight:bold;font-size:14px;">{escape(button[0])}</a></div>')
    return (
        '<div style="margin:0;padding:0;background:#eef0f5;font-family:Arial,Helvetica,sans-serif;">'
        '<div style="max-width:620px;margin:0 auto;padding:28px 12px;">'
        '<div style="background:#262a40;border-radius:10px 10px 0 0;padding:22px 28px;color:#ffffff;">'
        f'<div style="font-size:12px;color:#b9bfd6;">{escape(COMPANY_NAME)} &nbsp;|&nbsp; {escape(kicker)}</div>'
        f'<div style="font-size:22px;font-weight:bold;margin-top:8px;line-height:1.35;">{escape(title)}</div></div>'
        f'<div style="height:4px;background:{accent};"></div>'
        '<div style="background:#ffffff;padding:26px 28px;border-radius:0 0 10px 10px;color:#2c3245;'
        f'font-size:15px;line-height:1.65;">{body_html}{link}</div>'
        f'<div style="text-align:center;color:#7d849a;font-size:12px;padding:16px;">{escape(footer)}</div>'
        '</div></div>')


def detail_table(rows):
    cells = "".join(
        f'<tr><td style="padding:9px 14px 9px 0;color:#6b7288;width:150px;vertical-align:top;'
        f'border-bottom:1px solid #eceef4;">{escape(str(k))}</td>'
        f'<td style="padding:9px 0;font-weight:bold;border-bottom:1px solid #eceef4;">{escape(str(v))}</td></tr>'
        for k, v in rows if str(v).strip())
    return f'<table style="width:100%;border-collapse:collapse;font-size:14px;margin:6px 0 4px;">{cells}</table>'


def as_text(title, rows=(), extra=""):
    return "\n".join([title, ""] + [f"{k}: {v}" for k, v in rows if str(v).strip()] + (["", extra] if extra else []))


def leave_details(lv, emp=None):
    rows = [("Employee", lv.name)]
    if emp and emp.department:
        rows.append(("Department", emp.department))
    rows += [("Leave type", lv.kind), ("Dates", fmt_range(lv.start, lv.end)),
             ("Number of days", days_text(lv.days) + (f" ({lv.session.lower()})" if lv.session != "Full day" else ""))]
    return rows


def birthday_email(emp):
    title = f"Happy Birthday, {emp.name}!"
    line = f"Today is {emp.name}'s birthday."
    team = f" from the {emp.department} team" if emp.department else ""
    body = (f'<p style="margin:0 0 14px;font-size:17px;"><b>Today is {escape(emp.name)}\'s birthday.</b></p>'
            f'<p style="margin:0 0 14px;">Please join us in wishing {escape(emp.name)}{escape(team)} a very happy '
            'birthday and a wonderful year ahead.</p><p style="margin:0;">Warm wishes,<br>Germane Media HR</p>')
    text = f"{line}\n\nPlease join us in wishing {emp.name}{team} a very happy birthday.\n\nGermane Media HR"
    return title, text, email_layout("Birthday", title, body, accent="#d9488b")


def anniversary_email(emp, years):
    span = f"{years} year" + ("s" if years != 1 else "")
    title = f"Happy Work Anniversary, {emp.name}!"
    role = f", {emp.designation}," if emp.designation else ""
    body = (f'<p style="margin:0 0 14px;font-size:17px;"><b>{escape(emp.name)} completes {span} at Germane Media today.</b></p>'
            f'<p style="margin:0 0 14px;">Please join us in congratulating {escape(emp.name)}{escape(role)} and '
            'saying thank you for the work and commitment so far.</p>'
            '<p style="margin:0;">Warm wishes,<br>Germane Media HR</p>')
    text = f"{emp.name} completes {span} at Germane Media today.\n\nPlease join us in congratulating {emp.name}.\n\nGermane Media HR"
    return title, text, email_layout("Work anniversary", title, body, accent="#c77700")


def announcement_email(title, category, message, posted_by, button=None):
    body = paragraphs(message) + (f'<div style="margin-top:20px;padding-top:14px;border-top:1px solid #eceef4;'
                                  f'color:#6b7288;font-size:13px;">Posted by {escape(posted_by)}, {fmt_date(now_ist().date())}</div>')
    accent = "#c0392b" if category == "Important" else "#0f6cbd"
    return f"[{category}] {title}", f"{title}\n\n{message}\n\nPosted by {posted_by}", \
        email_layout(category, title, body, accent=accent, button=button)


def send_daily_wishes(store, mailer, now=None):
    """Email today's birthdays and work anniversaries to the team, once each.

    Safe to call many times and from several places: each email is claimed in the
    Email Log tab before it is sent. Returns the subjects that were sent.
    """
    now = now or now_ist()
    if now.hour < WISHES_FROM_HOUR or not mailer.ready:
        return []
    today = now.date()
    data = Data(store.read_all())
    birthdays, anniversaries = celebrations(data.employees, today)
    jobs = [(f"{today}|birthday|{e.email}", "Birthday", birthday_email(e)) for e in birthdays]
    jobs += [(f"{today}|anniversary|{e.email}", "Work anniversary", anniversary_email(e, y))
             for e, y in anniversaries]
    sent = []
    for key, kind, (subject, text, html) in jobs:
        live = lambda: [r for r in store.read_all()[EMAIL_LOG]
                        if r.get("Key") == key and not str(r.get("Status", "")).startswith("Failed")]
        if live():
            continue
        token = uuid.uuid4().hex
        store.append(EMAIL_LOG, {"Key": key, "Type": kind, "Subject": subject, "Status": "Sending",
                                 "Time": stamp(), "Token": token})
        first = live()
        if not first or first[0].get("Token") != token:
            store.update(EMAIL_LOG, {"Token": token}, {"Status": "Failed: already being sent"})
            continue
        try:
            count, failed = mailer.send_to_each(data.team_emails(), subject, text, html)
            status = "Sent" if count else "Failed: " + (failed[0][1][:200] if failed else "no recipients")
        except Exception as exc:
            count, status = 0, f"Failed: {str(exc)[:200]}"
        store.update(EMAIL_LOG, {"Token": token}, {"Status": status, "Sent To": f"{count} people", "Time": stamp()})
        if count:
            sent.append(subject)
    return sent
