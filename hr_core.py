"""Germane Media HR Portal: rules, Google Sheets storage and emails.

This file has no Streamlit code, so the portal (app.py) and the scheduled job
(daily_emails.py) share exactly the same leave, attendance and email logic.
"""
import calendar
import io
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

# Variable pay: how many months apart, counted from the joining date
VARIABLE_CYCLES = {"Monthly": 1, "Quarterly": 3, "Half-Yearly": 6, "Yearly": 12}
NO_VARIABLE = "No variable"

# Automatic emails (India time)
WISHES_FROM_HOUR = 8            # nothing goes out before this hour
WISHES_CATCH_UP_DAYS = 3        # belated wishes when nobody opened the portal on the day
FEEDBACK_AFTER_DAYS = 5         # yearly feedback reminder, days after the work anniversary
VARIABLE_EMAIL_DAY = 23
MONTH_END_HOUR = 20             # monthly attendance report, last day of the month
PROBATION_REMINDER_DAYS = 15
PENDING_REMINDER_DAYS = 2

# Used for birthdays where only the day and month are known (a leap year, so 29 Feb works)
UNKNOWN_YEAR = 1904

# ============================================================
# SHEET LAYOUT
# The first columns of the three original tabs are unchanged. New columns are
# only ever added on the right, so existing data stays where it is.
# ============================================================
DAILY, CORRECTIONS, DIRECTORY = "Daily Attendance", "Correction Requests", "Employee Directory"
LEAVES, COMP_REQUESTS, HOLIDAYS = "Leave Requests", "Comp-Off Requests", "Holidays"
ANNOUNCEMENTS, SETTINGS, EMAIL_LOG = "Announcements", "Settings", "Email Log"
ACTIVITY, TASKS = "Activity Log", "Onboarding and Exit"

SCHEMA = {
    DAILY: ["Employee Email", "Employee Name", "Date", "Check In", "Check Out",
            "Break Start", "Break End", "Status", "Last Updated", "Break Minutes"],
    CORRECTIONS: ["Request ID", "Employee Email", "Employee Name", "Attendance Date",
                  "Requested Check In", "Requested Check Out", "Reason", "Status",
                  "Approver Email", "Submitted At", "Decision", "Decided At"],
    DIRECTORY: ["Employee Email", "Employee Name", "Manager Email", "Active",
                "Employee ID", "Department", "Designation", "Employment Type",
                "Date of Joining", "Date of Birth", "Phone", "Confirmation Date",
                "Opening Leave Balance", "Opening Balance Date",
                "Variable Cycle", "Variable Amount", "Variable Due From", "Personal Email",
                "Address", "Emergency Contact", "Emergency Phone", "Blood Group",
                "Last Working Day"],
    LEAVES: ["Request ID", "Employee Email", "Employee Name", "Leave Type", "Applied As",
             "From", "To", "Session", "Days", "Reason", "Document", "Status",
             "Approver Email", "Submitted At", "Policy Notes", "Auto LOP",
             "Paid Days", "LOP Days", "Decision By", "Decided At", "Decision Note"],
    COMP_REQUESTS: ["Request ID", "Employee Email", "Employee Name", "Work Date", "Reason",
                    "Status", "Approver Email", "Submitted At", "Decision By", "Decided At"],
    HOLIDAYS: ["Date", "Holiday", "Applies To"],
    ANNOUNCEMENTS: ["Announcement ID", "Title", "Category", "Message", "Posted By",
                    "Posted At", "Emailed To"],
    SETTINGS: ["Key", "Value"],
    EMAIL_LOG: ["Key", "Type", "Subject", "Status", "Sent To", "Time", "Token"],
    ACTIVITY: ["Time", "Done By", "Action", "Employee Email", "Employee Name", "Details"],
    TASKS: ["Task ID", "Process", "Employee Email", "Employee Name", "Task", "Owner", "Due",
            "Status", "Done By", "Done At"],
}

# Columns an employee can change on their own profile
SELF_SERVICE = ["Phone", "Personal Email", "Address", "Emergency Contact", "Emergency Phone",
                "Blood Group", "Date of Birth"]
# Never included in emails to employees (rule book, section 18)
PRIVATE_COLUMNS = ["Variable Cycle", "Variable Amount", "Variable Due From"]

SELECTED_ONLY = "Select employees"  # a holiday for some people, chosen in Settings

# Starting holiday list: Zoho People for 2026, the TGM holiday calendar for 2027.
STARTING_HOLIDAYS = [
    ("2026-08-15", "Independence Day", ""), ("2026-09-04", "Janmashtami", ""),
    ("2026-09-14", "Ganesh Chaturthi", ""), ("2026-10-02", "Gandhi Jayanti", ""),
    ("2026-10-20", "Dussehra", ""), ("2026-11-09", "Diwali (Deepavali)", ""),
    ("2026-12-25", "Christmas Day", ""), ("2026-12-31", "New Year Eve", ""),
    ("2027-01-01", "New Year", ""), ("2027-01-15", "Makar Sankranti / Lohri", ""),
    ("2027-01-26", "Republic Day", ""), ("2027-03-09", "Eid-al-Fitr", SELECTED_ONLY),
    ("2027-03-22", "Holi", ""), ("2027-03-26", "Good Friday", ""),
    ("2027-04-15", "Ram Navami", SELECTED_ONLY), ("2027-05-17", "Eid-ul-Adha (Bakrid)", ""),
    ("2027-08-25", "Janmashtami", ""), ("2027-09-03", "Ganesh Chaturthi", ""),
    ("2027-10-08", "Dussehra", ""), ("2027-10-28", "Diwali", ""),
    ("2027-12-24", "Christmas Eve", SELECTED_ONLY), ("2027-12-31", "New Year's Eve", ""),
]

# Checklists: (task, owner, days from the joining date or last working day)
CHECKLISTS = {
    "Onboarding": [
        ("Offer letter and employment agreement signed", "HR", 0),
        ("ID, address and education documents collected", "HR", 0),
        ("Bank details received for salary", "HR", 3),
        ("Company email and tools set up", "HR", 0),
        ("Laptop and accessories handed over", "HR", 0),
        ("Read the employee policy handbook", "Employee", 3),
        ("Complete the My profile page", "Employee", 3),
        ("Introduce to the team and explain the role and goals", "Manager", 1),
        ("First month check-in", "Manager", 30),
    ],
    "Exit": [
        ("Work, documents and passwords handed over", "Manager", 0),
        ("Laptop and other company assets returned", "HR", 0),
        ("Company email and tool access removed", "HR", 0),
        ("Exit discussion held", "HR", 0),
        ("Salary slips downloaded", "Employee", 0),
        ("Experience and relieving letters issued", "HR", 0),
        ("Full and final settlement processed", "HR", 30),
    ],
}

SET_NOTIFY = "Leave Notification Emails"
SET_ADMINS = "Additional HR Admin Emails"
SET_VIEWERS = "Management Emails"
SET_START = "Portal Start Date"
SET_TRACK = "Attendance Start Date"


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
    text = re.sub(r"\s*([/.-])\s*", r"\1", text)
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


def fmt_birthday(d):
    return "—" if not d else d.strftime("%d %b" if d.year == UNKNOWN_YEAR else "%d %b %Y")


def clean_birth_date(born, joined=None):
    """Keep the day and month when the year cannot be right, for example a birth year after joining."""
    if born and born.year > (joined.year if joined else now_ist().year) - 15:
        return born.replace(year=UNKNOWN_YEAR)
    return born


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


def team_name(value):
    """One spelling per team, so the right working hours always apply."""
    text = " ".join(str(value or "").split())
    key = text.lower()
    for word, name in (("acqui", "Content Acquisition"), ("ad op", "Ad Operations"), ("adop", "Ad Operations"),
                       ("tech", "Technology"), ("sales", "Sales"), ("marketing", "Marketing"),
                       ("design", "Design"), ("founder", "Founder's Office")):
        if word in key:
            return name
    return "HR" if key in ("hr", "hr team", "human resources") else text


def variable_cycle(value):
    text = re.sub(r"[^a-z]", "", str(value or "").lower())
    if not text or text.startswith("no"):
        return ""
    for word, name in (("half", "Half-Yearly"), ("semi", "Half-Yearly"), ("quarter", "Quarterly"),
                       ("month", "Monthly"), ("year", "Yearly"), ("annual", "Yearly")):
        if word in text:
            return name
    return ""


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
    variable: str = ""
    variable_amount: float | None = None
    variable_from: date | None = None
    last_day: date | None = None

    @property
    def confirmation(self):
        if self.confirmed_on:
            return self.confirmed_on
        return add_months(self.joined, PROBATION_MONTHS) if self.joined else None

    def on_probation(self, day):
        return self.type == FULL_TIME and bool(self.joined) and day < self.confirmation

    @property
    def shift(self):
        team = team_name(self.department).lower()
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
    last_day = parse_date(row.get("Last Working Day"))
    has_opening = opening != "" and opening_date is not None
    return Employee(
        email=norm_email(row.get("Employee Email")),
        name=str(row.get("Employee Name", "")).strip() or norm_email(row.get("Employee Email")).split("@")[0],
        manager=norm_email(row.get("Manager Email")),
        active=(str(row.get("Active", "")).strip().lower() not in ("no", "false", "inactive", "0")
                and not (last_day and last_day < now_ist().date())),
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
        variable=variable_cycle(row.get("Variable Cycle")),
        variable_amount=to_float(row.get("Variable Amount"), None),
        variable_from=parse_date(row.get("Variable Due From")),
        last_day=last_day,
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


def variable_period(emp, year, month):
    """(start, end) of the variable pay period that falls due in this month, or None."""
    begin = emp.variable_from or emp.joined
    if not emp.variable or not begin:
        return None
    gap = (year - begin.year) * 12 + month - begin.month
    step = VARIABLE_CYCLES[emp.variable]
    if gap <= 0 or gap % step:
        return None
    return add_months(begin, gap - step), add_months(begin, gap) - timedelta(days=1)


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
        off = holidays(emp) if callable(holidays) else holidays
        begin = max(first, tracked_from, emp.joined or first)
        out = {"Employee ID": emp.emp_id, "Employee": emp.name, "Email": emp.email,
               "Department": emp.department, "Manager Email": emp.manager, "Working Days": 0,
               "Present": 0.0, "Paid Leave": 0.0, "LOP Leave": 0.0, "Absent": 0.0,
               "Total LOP": 0.0, "Late In": 0, "Early In": 0, "Early Out": 0,
               "Short Hours": 0, "Missed Check-out": 0, "Hours Worked": 0.0}
        end = min(last, emp.last_day) if emp.last_day else last
        for i in range((end - begin).days + 1):
            day = begin + timedelta(days=i)
            st = day_status(emp, day, daily_by_key.get((emp.email, day)), leaves, off, today)
            punched = st.tone == "good"
            if punched:
                out["Hours Worked"] += max(0, span_minutes(st.row) - break_minutes(st.row)) / 60
            if not is_working_day(day, off):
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
    "Department": ["department", "team"],
    "Designation": ["designation", "title", "job title"],
    "Employment Type": ["employment type", "employee type"],
    "Date of Joining": ["date of joining", "joining date", "doj", "dateofjoining"],
    "Date of Birth": ["date of birth", "birth date", "dob", "birthday"],
    "Variable Cycle": ["variable cycle", "variable disbured", "variable disbursed", "variable"],
    "Variable Amount": ["variable amount"],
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
        clean = {str(k).strip().lower().replace("*", "").strip(): _cell(v) for k, v in record.items()}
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
        known = any(norm_email(r.get("Employee Email")) == email and r.get("Employment Type") for r in existing_rows)
        if "Employment Type" in row or not known:
            # Without a type column, "... Intern" and "... Consultant" designations decide it.
            row["Employment Type"] = employment_type(row.get("Employment Type") or row.get("Designation") or FULL_TIME)
        if "Department" in row:
            row["Department"] = team_name(row["Department"])
        if "Variable Cycle" in row:
            row["Variable Cycle"] = variable_cycle(row["Variable Cycle"]) or NO_VARIABLE
        for column in ("Date of Joining", "Date of Birth", "Confirmation Date", "Opening Balance Date"):
            if column in row:
                parsed = parse_date(row[column])
                if parsed:
                    row[column] = parsed.isoformat()
                else:
                    warnings.append(f"{name}: could not read {column} \"{row.pop(column)}\".")
        if "Date of Birth" in row:
            row["Date of Birth"] = clean_birth_date(parse_date(row["Date of Birth"]),
                                                    parse_date(row.get("Date of Joining"))).isoformat()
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
            self.append_many(HOLIDAYS, [{"Date": d, "Holiday": n, "Applies To": a} for d, n, a in STARTING_HOLIDAYS])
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
        self.holidays, self.partial_holidays = {}, {}
        for r in raw[HOLIDAYS]:
            day, name = parse_date(r.get("Date")), str(r.get("Holiday", "")) or "Holiday"
            applies = str(r.get("Applies To", "")).strip()
            if day and applies:
                self.partial_holidays[day] = (name, {e for e in split_emails(applies) if "@" in e})
            elif day:
                self.holidays[day] = name
        self.daily = {}
        for row in raw[DAILY]:
            key = (norm_email(row.get("Employee Email")), parse_date(row.get("Date")))
            self.daily.setdefault(key, row)
        self.settings = {str(r.get("Key", "")).strip(): str(r.get("Value", "")).strip() for r in raw[SETTINGS]}
        self.portal_start = parse_date(self.settings.get(SET_START)) or now_ist().date()
        self.notify = split_emails(self.settings.get(SET_NOTIFY)) or [HR_EMAIL]
        self.admins = {HR_EMAIL} | {e for e in split_emails(self.settings.get(SET_ADMINS)) if is_company_email(e)}
        # Management can see every employee's details but only HR can change them.
        self.viewers = {e for e in split_emails(self.settings.get(SET_VIEWERS)) if is_company_email(e)}
        self.tracked_from = parse_date(self.settings.get(SET_TRACK)) or self.portal_start

    def holidays_for(self, person):
        """Company holidays plus the select-employee holidays this person is on."""
        email = person if isinstance(person, str) else person.email
        extra = {d: name for d, (name, people) in self.partial_holidays.items() if email in people}
        return {**self.holidays, **extra} if extra else self.holidays

    def report(self, employees, year, month, today):
        return monthly_report(employees, self.daily, self.leaves, self.holidays_for, year, month, today, self.tracked_from)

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
            if lv.status == APPROVED and leave_on(lv, day, self.holidays_for(lv.email))[0]:
                emp = self.by_email.get(lv.email)
                if emp is None or emp.active:
                    found.append((emp or Employee(lv.email, lv.name), lv))
        return sorted(found, key=lambda x: x[0].name.lower())

    def approver_for(self, emp):
        """The reporting manager, or HR when no valid manager is set."""
        if is_company_email(emp.manager) and emp.manager != emp.email:
            return emp.manager
        return HR_EMAIL

    def task_owner(self, task):
        """Email of the person who has to do an onboarding or exit task."""
        email = norm_email(task.get("Employee Email"))
        if task.get("Owner") == "Employee":
            return email
        if task.get("Owner") == "Manager":
            return self.approver_for(self.by_email.get(email) or Employee(email, ""))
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


def birthday_email(emp, missed=None):
    title = f"Happy {'Belated ' if missed else ''}Birthday, {emp.name}!"
    line = f"It was {emp.name}'s birthday on {missed:%d %B}." if missed else f"Today is {emp.name}'s birthday."
    team = f" from the {emp.department} team" if emp.department else ""
    body = (f'<p style="margin:0 0 14px;font-size:17px;"><b>{escape(line)}</b></p>'
            f'<p style="margin:0 0 14px;">Please join us in wishing {escape(emp.name)}{escape(team)} a very happy '
            'birthday and a wonderful year ahead.</p><p style="margin:0;">Warm wishes,<br>Germane Media HR</p>')
    text = f"{line}\n\nPlease join us in wishing {emp.name}{team} a very happy birthday.\n\nGermane Media HR"
    return title, text, email_layout("Birthday", title, body, accent="#d9488b")


def anniversary_email(emp, years, missed=None):
    span = f"{years} year" + ("s" if years != 1 else "")
    title = f"Happy Work Anniversary, {emp.name}!"
    role = f", {emp.designation}," if emp.designation else ""
    line = f"{emp.name} completed {span} at Germane Media on {missed:%d %B}." if missed else \
        f"{emp.name} completes {span} at Germane Media today."
    body = (f'<p style="margin:0 0 14px;font-size:17px;"><b>{escape(line)}</b></p>'
            f'<p style="margin:0 0 14px;">Please join us in congratulating {escape(emp.name)}{escape(role)} and '
            'saying thank you for the work and commitment so far.</p>'
            '<p style="margin:0;">Warm wishes,<br>Germane Media HR</p>')
    text = f"{line}\n\nPlease join us in congratulating {emp.name}.\n\nGermane Media HR"
    return title, text, email_layout("Work anniversary", title, body, accent="#c77700")


def announcement_email(title, category, message, posted_by, button=None):
    body = paragraphs(message) + (f'<div style="margin-top:20px;padding-top:14px;border-top:1px solid #eceef4;'
                                  f'color:#6b7288;font-size:13px;">Posted by {escape(posted_by)}, {fmt_date(now_ist().date())}</div>')
    accent = "#c0392b" if category == "Important" else "#0f6cbd"
    return f"[{category}] {title}", f"{title}\n\n{message}\n\nPosted by {posted_by}", \
        email_layout(category, title, body, accent=accent, button=button)


def checklist_rows(process, emp, base):
    """Rows for the Onboarding and Exit tab, due from the joining date or last working day."""
    return [{"Task ID": new_id("T"), "Process": process, "Employee Email": emp.email, "Employee Name": emp.name,
             "Task": task, "Owner": owner, "Due": base + timedelta(days=days), "Status": PENDING}
            for task, owner, days in CHECKLISTS[process]]


# ============================================================
# MONTHLY SHEETS
# ============================================================
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def make_workbook(sheets):
    """[(title, headers, rows)] -> .xlsx bytes"""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    book = Workbook()
    book.remove(book.active)
    for title, headers, rows in sheets:
        ws = book.create_sheet(title)
        ws.append(headers)
        for row in rows:
            ws.append(["" if v is None else v for v in row])
        for line in ws.iter_rows(min_row=2):
            for cell in line:
                if cell.data_type == "f":  # text from employees must not run as a formula
                    cell.data_type = "s"
                cell.alignment = Alignment(vertical="top", wrap_text=True)
        for cell in ws[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="262A40")
            cell.alignment = Alignment(vertical="center", wrap_text=True)
        for i, header in enumerate(headers, start=1):
            longest = max([len(str(header))] + [len(str(r[i - 1] if r[i - 1] is not None else "")) for r in rows])
            ws.column_dimensions[get_column_letter(i)].width = min(48, max(10, longest + 2))
        ws.freeze_panes = "A2"
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def variable_due(data, year, month):
    due = []
    for emp in data.active:
        period = variable_period(emp, year, month)
        if period:
            due.append((emp, period))
    return due


VARIABLE_HEADERS = ["Employee ID", "Employee", "Department", "Designation", "Reporting Manager", "Date of Joining",
                    "Cycle", "Period", "Variable Amount (INR)"]


def variable_rows(data, due):
    return [[e.emp_id, e.name, e.department, e.designation,
             data.by_email[e.manager].name if e.manager in data.by_email else e.manager, fmt_date(e.joined),
             e.variable, fmt_range(*period), e.variable_amount if e.variable_amount is not None else "Not set"]
            for e, period in due]


def leave_decision(data, email, day):
    """Was there a leave request for this day, and was it approved?"""
    found = [lv.status for lv in data.leaves if lv.email == email and lv.start <= day <= lv.end]
    for status, text in ((APPROVED, "Approved"), (PENDING, "Waiting for approval"), (REJECTED, "Rejected")):
        if status in found:
            return text
    return "No request"


def attendance_workbook(data, year, month, today):
    """Summary, every absence with its leave status, late check-ins, and a day-by-day count."""
    first = date(year, month, 1)
    last = min(date(year, month, calendar.monthrange(year, month)[1]), today)
    people = [e for e in data.employees if e.type or e.joined or e.active]
    people = sorted((e for e in people if (e.active or (e.last_day and e.last_day >= first))
                     and not (e.joined and e.joined > last)), key=lambda e: e.name.lower())
    summary = data.report(people, year, month, today)
    absences, late, days, unapproved = [], [], [], {}
    for i in range((last - first).days + 1):
        day = first + timedelta(days=i)
        if day < data.tracked_from:
            continue
        counts = {"present": 0, "late": 0, "leave": [], "absent": []}
        for emp in people:
            if (emp.joined and day < emp.joined) or (emp.last_day and day > emp.last_day):
                continue
            off = data.holidays_for(emp)
            st = day_status(emp, day, data.daily.get((emp.email, day)), data.leaves, off, today)
            if not is_working_day(day, off):
                continue
            if st.tone == "good":
                counts["present"] += 1
                if "Late in" in st.flags:
                    counts["late"] += 1
                    due, came = emp.shift[0], parse_time(st.row.get("Check In"))
                    late.append([emp.name, emp.department, fmt_date(day, True), fmt_time(due), fmt_time(came),
                                 int(_gap(due, came))])
            if st.leave:
                counts["leave"].append(emp.name)
                pay = "Paid" if st.paid_share >= st.leave_share else "LOP" if not st.paid_share else "Part paid"
                absences.append([emp.name, emp.department, fmt_date(day, True), fmt_days(st.leave_share),
                                 "On leave", "Approved", pay, st.leave.reason])
            elif st.label == "Absent":
                counts["absent"].append(emp.name)
                decision = leave_decision(data, emp.email, day)
                unapproved[emp.email] = unapproved.get(emp.email, 0) + 1
                absences.append([emp.name, emp.department, fmt_date(day, True), "1", "Absent", decision, "LOP", ""])
        if counts["present"] or counts["leave"] or counts["absent"]:
            days.append([fmt_date(day, True), counts["present"], counts["late"], len(counts["leave"]),
                         len(counts["absent"]), ", ".join(counts["leave"]), ", ".join(counts["absent"])])
    for row in summary:
        row["Absent Without Approved Leave"] = unapproved.get(row["Email"], 0)
    columns = ["Employee ID", "Employee", "Department", "Working Days", "Present", "Paid Leave", "LOP Leave",
               "Absent Without Approved Leave", "Total LOP", "Late In", "Early Out", "Short Hours",
               "Missed Check-out", "Hours Worked"]
    content = make_workbook([
        ("Summary", columns, [[r[c] for c in columns] for r in summary]),
        ("Absences and leave", ["Employee", "Department", "Date", "Days", "Status", "Leave request", "Pay", "Reason"], absences),
        ("Late check-ins", ["Employee", "Department", "Date", "Start time", "Checked in", "Minutes after start"], late),
        ("Day by day", ["Date", "Present", "Late", "On leave", "Absent", "Who was on leave", "Who was absent"], days),
    ])
    return content, summary


# ============================================================
# AUTOMATIC EMAILS
# ============================================================
def html_table(headers, rows):
    head = "".join(f'<th style="padding:8px;text-align:left;background:#f5f6fa;">{escape(str(h))}</th>' for h in headers)
    body = "".join("<tr>" + "".join(f'<td style="padding:8px;border-bottom:1px solid #eceef4;">{escape(str(v))}</td>'
                                    for v in row) + "</tr>" for row in rows)
    return f'<table style="width:100%;border-collapse:collapse;font-size:13px;margin-top:12px;"><tr>{head}</tr>{body}</table>'


def planned_emails(data, now):
    """Every automatic email that should have gone out by now: (key, kind, subject, text, html, recipients, files).

    Each one has its own key in the Email Log, so listing it again never sends it twice.
    """
    today, jobs, team = now.date(), [], data.team_emails()
    # Nothing from before the portal started is sent late.
    start = parse_date(data.settings.get(SET_START)) or date.min

    # Birthdays and work anniversaries: everyone
    for back in range(WISHES_CATCH_UP_DAYS + 1):
        day = today - timedelta(days=back)
        if day < start:
            break
        birthdays, anniversaries = celebrations(data.employees, day)
        wishes = [(e, "birthday", "Birthday", birthday_email(e, day if back else None)) for e in birthdays]
        wishes += [(e, "anniversary", "Work anniversary", anniversary_email(e, y, day if back else None))
                   for e, y in anniversaries]
        jobs += [(f"{day}|{code}|{e.email}", kind, *mail, team, ()) for e, code, kind, mail in wishes]

    # Yearly feedback call: reporting manager, 5 days after the work anniversary
    for back in range(FEEDBACK_AFTER_DAYS, FEEDBACK_AFTER_DAYS + WISHES_CATCH_UP_DAYS + 1):
        day = today - timedelta(days=back)
        if day + timedelta(days=FEEDBACK_AFTER_DAYS) < start:
            break
        for e, years in celebrations(data.employees, day)[1]:
            subject = f"Please schedule a yearly feedback call with {e.name}"
            text = (f"{e.name} completed {years} year{'s' if years > 1 else ''} at Germane Media on {fmt_date(day)}. "
                    "Please hold a yearly feedback call with them and share the main points with HR.")
            jobs.append((f"{day}|feedback|{e.email}", "Yearly feedback", subject, text,
                         email_layout("Yearly feedback", subject, paragraphs(text) + detail_table(
                             [("Employee", e.name), ("Designation", e.designation), ("Date of joining", fmt_date(e.joined))])),
                         [data.approver_for(e)], ()))

    # Variable pay: HR, on the 23rd
    if now.day >= VARIABLE_EMAIL_DAY:
        due, label = variable_due(data, now.year, now.month), f"{now:%B %Y}"
        subject = f"Variable pay due in {label}: {len(due)} " + ("person" if len(due) == 1 else "people")
        rows = variable_rows(data, due)
        if due:
            text = f"Variable pay is due for {len(due)} {'person' if len(due) == 1 else 'people'} in {label}. The sheet is attached."
            if any(e.variable_amount is None for e, _ in due):
                text += " Some amounts are not set yet. Add them on the Employees page of the portal."
            table = html_table(["Employee", "Cycle", "Period", "Amount (INR)"], [[r[1], r[6], r[7], r[8]] for r in rows])
            files = ((f"variable_pay_{now:%Y_%m}.xlsx", XLSX, make_workbook([("Variable pay", VARIABLE_HEADERS, rows)])),)
        else:
            text, table, files = f"Nobody has variable pay due in {label}.", "", ()
        jobs.append((f"{now:%Y-%m}|variable", "Variable pay", subject, text,
                     email_layout("Variable pay", subject, paragraphs(text) + table), [HR_EMAIL], files))

    # Attendance report: HR, on the last evening of the month (or the next days if it was missed)
    end = date(now.year, now.month, calendar.monthrange(now.year, now.month)[1])
    if today != end or now.hour < MONTH_END_HOUR:
        end = today.replace(day=1) - timedelta(days=1) if today.day <= 5 else None
    if end and data.tracked_from <= end and data.active:
        content, summary = attendance_workbook(data, end.year, end.month, end + timedelta(days=1))
        subject = f"Attendance report: {end:%B %Y}"
        total = lambda column: fmt_days(sum(r[column] for r in summary))
        text = (f"The attendance report for {end:%B %Y} is attached. It lists every absence and whether leave was approved, "
                "late check-ins, and who was away on each day.")
        body = paragraphs(text) + detail_table([
            ("Employees", len(summary)), ("Paid leave days", total("Paid Leave")), ("LOP leave days", total("LOP Leave")),
            ("Days absent without approved leave", total("Absent Without Approved Leave")), ("Late check-ins", total("Late In"))])
        away = [r for r in summary if r["Absent Without Approved Leave"] or r["Late In"] or r["Paid Leave"] or r["LOP Leave"]]
        body += html_table(["Employee", "Leave", "Absent, not approved", "Late"], [
            [r["Employee"], fmt_days(r["Paid Leave"] + r["LOP Leave"]), r["Absent Without Approved Leave"], r["Late In"]] for r in away])
        jobs.append((f"{end:%Y-%m}|attendance", "Attendance report", subject, text,
                     email_layout("Attendance", subject, body), [HR_EMAIL],
                     ((f"attendance_{end:%Y_%m}.xlsx", XLSX, content),)))

    # Probation ending: reporting manager and HR
    for e in data.active:
        if e.type == FULL_TIME and e.joined and today <= e.confirmation <= today + timedelta(days=PROBATION_REMINDER_DAYS):
            subject = f"{e.name}'s probation ends on {fmt_date(e.confirmation)}"
            text = ("Please decide whether to confirm the probation or extend it, and tell HR. "
                    "To extend it, HR sets a later confirmation date in the portal.")
            jobs.append((f"{e.confirmation}|probation|{e.email}", "Probation ending", subject, text,
                         email_layout("Probation", subject, paragraphs(text) + detail_table(
                             [("Employee", e.name), ("Designation", e.designation), ("Joined", fmt_date(e.joined))])),
                         list(dict.fromkeys([data.approver_for(e), HR_EMAIL])), ()))

    # Leave requests nobody has answered: the approver, once
    for lv in data.leaves:
        sent = parse_date(lv.submitted)
        if lv.status == PENDING and lv.approver and sent and (today - sent).days >= PENDING_REMINDER_DAYS:
            subject = f"Reminder: {lv.name}'s leave request is waiting for you"
            text = f"{lv.name} asked for leave on {fmt_date(sent)}. Please approve or reject it in the HR Portal."
            jobs.append((f"{lv.id}|reminder", "Leave reminder", subject, text,
                         email_layout("Leave request", subject, paragraphs(text) + detail_table(leave_details(lv, data.by_email.get(lv.email)))),
                         [lv.approver], ()))

    # Onboarding and exit tasks past their due date: whoever has to do them, at most once a week
    overdue = {}
    for r in data.raw[TASKS]:
        due = parse_date(r.get("Due"))
        if r.get("Status") == PENDING and due and due < today:
            overdue.setdefault(data.task_owner(r), []).append((fmt_date(due), f'{r["Employee Name"]}: {r["Task"]}'))
    for person, tasks in overdue.items():
        subject = f"{len(tasks)} HR task" + ("s are" if len(tasks) > 1 else " is") + " overdue"
        text = "Please complete these tasks in the HR Portal:\n" + "\n".join(f"{t} (due {d})" for d, t in tasks)
        year, week, _ = today.isocalendar()
        jobs.append((f"{year}-W{week}|tasks|{person}", "Task reminder", subject, text,
                     email_layout("Tasks", subject, paragraphs("Please complete these tasks in the HR Portal.") + detail_table(tasks)),
                     [person], ()))
    return jobs


def send_scheduled_emails(store, mailer, now=None):
    """Send every automatic email that is due, once each. Returns the subjects that were sent.

    Safe to call many times and from several places: each email is claimed in the
    Email Log tab before it is sent.
    """
    now = now or now_ist()
    if now.hour < WISHES_FROM_HOUR or not mailer.ready:
        return []
    data = Data(store.read_all())
    open_rows = lambda rows, key: [r for r in rows if r.get("Key") == key and not str(r.get("Status", "")).startswith("Failed")]
    sent = []
    for key, kind, subject, text, html, recipients, files in planned_emails(data, now):
        if open_rows(data.raw[EMAIL_LOG], key) or not recipients:
            continue
        token = uuid.uuid4().hex
        store.append(EMAIL_LOG, {"Key": key, "Type": kind, "Subject": subject, "Status": "Sending",
                                 "Time": stamp(), "Token": token})
        first = open_rows(store.read_all()[EMAIL_LOG], key)
        if not first or first[0].get("Token") != token:
            store.update(EMAIL_LOG, {"Token": token}, {"Status": "Failed: already being sent"})
            continue
        try:
            count, failed = mailer.send_to_each(recipients, subject, text, html, attachments=files)
            status = "Sent" if count else "Failed: " + (failed[0][1][:200] if failed else "no recipients")
        except Exception as exc:
            count, status = 0, f"Failed: {str(exc)[:200]}"
        to = recipients[0] if count == 1 and len(recipients) == 1 else f"{count} people"
        store.update(EMAIL_LOG, {"Token": token}, {"Status": status, "Sent To": to if count else "", "Time": stamp()})
        if count:
            sent.append(subject)
    return sent
