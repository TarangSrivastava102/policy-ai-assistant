import copy
import sys
from datetime import date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import hr_core as h

START = date(2026, 1, 1)


class MemoryStore:
    url = "https://docs.google.com/spreadsheets/d/example"

    def __init__(self, **tabs):
        self.data = {t: [] for t in h.SCHEMA}
        for tab, rows in tabs.items():
            self.data[getattr(h, tab)] = [dict(r) for r in rows]

    def read_all(self):
        out = {}
        for tab, rows in self.data.items():
            out[tab] = [{**{c: "" for c in h.SCHEMA[tab]}, **{k: str(v) for k, v in r.items()}, "_row": i}
                        for i, r in enumerate(rows, 2)]
        return copy.deepcopy(out)

    def append_many(self, tab, rows):
        assert all(k in h.SCHEMA[tab] for r in rows for k in r)
        self.data[tab] += [{k: h._plain(v) for k, v in r.items()} for r in rows]

    def append(self, tab, row):
        self.append_many(tab, [row])

    def update(self, tab, match, changes):
        assert all(k in h.SCHEMA[tab] for k in changes)
        row = h.find_row(self.read_all()[tab], match)
        if not row:
            return False
        self.data[tab][row["_row"] - 2].update({k: h._plain(v) for k, v in changes.items()})
        return True

    def upsert(self, tab, key, rows):
        for r in rows:
            if not self.update(tab, {key: r[key]}, r):
                self.append(tab, r)

    def delete(self, tab, match):
        row = h.find_row(self.read_all()[tab], match)
        if row:
            self.data[tab].pop(row["_row"] - 2)


class FakeMailer(h.Mailer):
    def __init__(self):
        super().__init__("hr@thegermanemedia.com", "x")
        self.sent = []

    def send(self, messages):
        self.sent += messages
        return []


def emp(kind=h.FULL_TIME, joined=date(2026, 1, 10), **kw):
    return h.Employee("a@thegermanemedia.com", "Asha", type=kind, joined=joined, **kw)


def leave(start, paid, end=None, status=h.APPROVED, days=None, **kw):
    return h.Leave("L", "a@thegermanemedia.com", "Asha", h.CASUAL, h.PLANNED, start, end or start,
                   "Full day", days or paid, "", status, "", paid=paid, **kw)


def bal(e, day, leaves=()):
    return h.leave_balance(e, leaves, day, START)


def test_policy_examples_for_confirmed_staff():
    e = emp()
    assert bal(e, date(2026, 5, 9)) == 4.5
    assert bal(e, date(2026, 5, 10)) == 6      # 4 months
    assert bal(e, date(2026, 6, 10)) == 7.5    # 5 months


def test_probation_credits_one_a_month_then_top_up():
    e = emp()
    assert [bal(e, date(2026, m, 10)) for m in (1, 2, 3)] == [0, 1, 2]
    assert bal(e, date(2026, 4, 9)) == 2
    assert bal(e, date(2026, 4, 10)) == 4.5
    late = emp(confirmed_on=date(2026, 5, 10))
    assert bal(late, date(2026, 5, 9)) == 3
    assert bal(late, date(2026, 5, 10)) == 6


def test_interns_and_consultants():
    assert bal(emp(h.INTERN), date(2026, 6, 10)) == 5
    assert bal(emp(h.CONSULTANT), date(2026, 6, 10)) == 0
    assert h.split_paid_lop(emp(h.CONSULTANT), [], h.CASUAL, date(2026, 6, 10), 2, START) == (0, 2)


def test_carry_forward_is_lower_of_balance_and_30_percent():
    assert bal(emp(), date(2027, 1, 9)) == 16.5
    assert bal(emp(), date(2027, 1, 10)) == 5.4
    assert bal(emp(h.INTERN), date(2027, 1, 10)) == 3.6
    used = [leave(date(2026, 11, 2), 15)]
    assert bal(emp(), date(2027, 1, 10), used) == 3
    assert bal(emp(), date(2027, 2, 10)) == 6.9


def test_month_end_joining_date():
    e = emp(h.INTERN, date(2026, 1, 31))
    assert bal(e, date(2026, 2, 27)) == 0
    assert bal(e, date(2026, 2, 28)) == 1
    assert bal(e, date(2026, 3, 30)) == 1
    assert bal(e, date(2026, 3, 31)) == 2


def test_opening_balance_replaces_history():
    e = emp(joined=date(2024, 1, 1), opening=10.5, opening_date=date(2026, 12, 28))
    assert bal(e, date(2026, 12, 28)) == 10.5
    assert bal(e, date(2026, 12, 28), [leave(date(2026, 11, 2), 3)]) == 10.5
    assert bal(e, date(2027, 1, 1)) == 5.4
    assert bal(e, date(2027, 2, 1)) == 6.9


def test_joined_before_portal_without_opening_balance():
    e = emp(joined=date(2024, 3, 15))
    assert h.leave_balance(e, [], date(2026, 12, 28), date(2026, 12, 28)) == 13.5  # 9 months since 15 Mar
    assert h.leave_balance(e, [], date(2027, 3, 15), date(2026, 12, 28)) == 5.4


def test_policy_lop_example():
    assert h.split_paid_lop(emp(), [], h.CASUAL, date(2026, 5, 11), 7, START) == (6, 1)


def test_new_leave_cannot_spend_days_promised_to_later_leave():
    later = [leave(date(2026, 6, 15), 7.5)]
    assert h.split_paid_lop(emp(), later, h.CASUAL, date(2026, 5, 11), 2, START) == (0, 2)
    later = [leave(date(2026, 6, 15), 6)]
    assert h.split_paid_lop(emp(), later, h.CASUAL, date(2026, 5, 11), 2, START) == (1.5, 0.5)


def test_leave_days_skip_weekends_and_holidays():
    hol = {date(2026, 12, 31): "NYE"}
    assert h.count_leave_days(date(2026, 12, 30), date(2027, 1, 4), "Full day", hol) == 3
    assert h.count_leave_days(date(2026, 12, 30), date(2026, 12, 30), "First half", hol) == 0.5
    assert h.count_leave_days(date(2026, 12, 31), date(2026, 12, 31), "First half", hol) == 0
    lv = leave(date(2026, 12, 30), 1, end=date(2027, 1, 4), days=3)
    shares = [h.leave_on(lv, date(2026, 12, 30), hol), h.leave_on(lv, date(2026, 12, 31), hol),
              h.leave_on(lv, date(2027, 1, 1), hol), h.leave_on(lv, date(2027, 1, 4), hol)]
    assert shares == [(1, 1), (0, 0), (1, 0), (1, 0)]


def test_notice_periods():
    now = datetime(2026, 6, 1, 9, 0)
    ok = lambda *a: h.check_notice(*a, now) == ([], False)
    assert ok(h.PLANNED, date(2026, 6, 8), 2) and not ok(h.PLANNED, date(2026, 6, 7), 1)
    assert ok(h.PLANNED, date(2026, 6, 15), 3) and not ok(h.PLANNED, date(2026, 6, 14), 3)
    assert ok(h.PLANNED, date(2026, 7, 1), 5) and not ok(h.PLANNED, date(2026, 6, 30), 5)
    assert ok(h.URGENT, date(2026, 6, 2), 1) and not ok(h.URGENT, date(2026, 6, 1), 1)
    today = date(2026, 6, 1)
    assert not h.check_notice(h.URGENT, today, 1, datetime(2026, 6, 1, 10, 0))[1]
    assert h.check_notice(h.URGENT, today, 1, datetime(2026, 6, 1, 10, 1))[1]
    assert not h.check_notice(h.MEDICAL, today, 1, datetime(2026, 6, 1, 15, 0))[1]


def punch(i, o="", **kw):
    return {"Check In": i, "Check Out": o, **kw}


def test_grace_window_and_hours():
    d, t = date(2026, 6, 1), date(2026, 6, 2)
    f = lambda e, i, o: h.attendance_flags(e, punch(i, o), d, t)
    ten, half = emp(department="Technology"), emp(department="CONTENT ACQUISITION TEAM")
    assert f(ten, "09:45:00", "19:00:00") == [] == f(ten, "10:15:59", "19:16:00")
    assert f(ten, "9:44:00", "19:00:00") == ["Early in"]
    assert f(ten, "10:16:00", "19:20:00") == ["Late in"]
    assert f(half, "10:45:00", "19:45:00") == []
    assert f(half, "10:00:00", "19:30:00") == ["Early in"]
    assert f(ten, "10:00:00", "18:00:00") == ["Short hours", "Early out"]
    assert f(ten, "10:00:00", "") == ["Missed check-out"]


def test_breaks_old_and_new_rows():
    assert h.break_minutes({"Break Start": "13:00:00", "Break End": "14:00:00"}) == 60
    assert h.break_minutes({"Break Start": "16:00:00", "Break End": "16:10:00", "Break Minutes": "70"}) == 70
    now = datetime(2026, 6, 1, 16, 10)
    assert h.break_minutes({"Break Start": "16:00:00", "Break End": "", "Break Minutes": "60"}, now) == 70


def test_monthly_report():
    e = emp()
    daily = {(e.email, date(2026, 6, 1)): punch("10:00:00", "19:00:00"),
             (e.email, date(2026, 6, 2)): punch("11:00:00", "20:00:00")}
    lvs = [leave(date(2026, 6, 3), 1, end=date(2026, 6, 4), days=2)]
    r = h.monthly_report([e], daily, lvs, {}, 2026, 6, date(2026, 6, 8), START)[0]
    assert (r["Working Days"], r["Present"], r["Paid Leave"], r["LOP Leave"], r["Absent"], r["Total LOP"]) == (5, 2, 1, 1, 1, 2)
    assert r["Late In"] == 1 and r["Hours Worked"] == 18


def test_celebrations_and_leap_day():
    e = emp(joined=date(2024, 6, 1), born=date(2000, 2, 29))
    assert h.celebrations([e], date(2026, 6, 1)) == ([], [(e, 2)])
    assert h.celebrations([e], date(2024, 6, 1)) == ([], [])
    assert h.celebrations([e], date(2027, 2, 28))[0] == [e]
    assert h.celebrations([e], date(2028, 2, 28))[0] == []


def directory():
    return [{"Employee Email": f"{n}@thegermanemedia.com", "Employee Name": n.title(), "Active": a,
             "Date of Birth": b, "Date of Joining": "2024-06-01"}
            for n, a, b in (("asha", "Yes", "1995-06-01"), ("bala", "", ""), ("gone", "No", "1990-06-01"))]


def test_wishes_go_out_once():
    store, mail = MemoryStore(DIRECTORY=directory()), FakeMailer()
    assert h.send_scheduled_emails(store, mail, datetime(2026, 6, 1, 7, 59)) == []
    sent = h.send_scheduled_emails(store, mail, datetime(2026, 6, 1, 9, 0))
    assert len(sent) == 3  # one birthday, two anniversaries
    assert len(mail.sent) == 6 and {m["To"] for m in mail.sent} == {"asha@thegermanemedia.com", "bala@thegermanemedia.com"}
    assert h.send_scheduled_emails(store, mail, datetime(2026, 6, 1, 9, 5)) == []
    assert len(mail.sent) == 6


def test_zoho_import():
    rows, warn = h.rows_from_import([
        {"Employee ID": 1, "First Name": "ABHISHEK", "Last Name": ".", "Email address": "abhi@thegermanemedia.com",
         "Employment Type": "Permanent", "Date of Joining": "01-02-2023", "Employee Status": "Active"},
        {"Employee ID": "CON002", "First Name": "SACHIN", "Last Name": "VERMA", "Email address": "S@thegermanemedia.com",
         "Employment Type": "On Contract", "Date of Joining": "18-11-2024", "Reporting Manager": "1 - ABHISHEK ."},
        {"First Name": "No", "Last Name": "Mail"}], [], date(2026, 12, 28))
    assert rows[0]["Date of Joining"] == "2023-02-01" and rows[0]["Employee Name"] == "Abhishek"
    assert rows[1]["Employment Type"] == h.CONSULTANT and rows[1]["Manager Email"] == "abhi@thegermanemedia.com"
    assert len(rows) == 2 and len(warn) == 1


def test_comp_off_needs_approval_and_punch():
    reqs = [{"Employee Email": "a@x", "Work Date": d, "Status": s} for d, s in
            (("2026-06-06", "Approved"), ("2026-06-07", "Approved"), ("2026-06-13", "Pending"))]
    daily = [{"Employee Email": "a@x", "Date": "2026-06-06", "Check In": "10:00:00"},
             {"Employee Email": "a@x", "Date": "2026-06-13", "Check In": "10:00:00"}]
    assert h.comp_off_credits("a@x", reqs, daily, date(2026, 7, 1)) == 1


class FakeWorksheet:
    def __init__(self, title, grid, cols):
        self.title, self.grid, self.col_count = title, grid, cols

    def freeze(self, rows):
        pass

    def add_cols(self, n):
        self.col_count += n

    def _put(self, a1, values):
        import re
        letters, number = re.fullmatch(r"([A-Z]+)(\d+)", a1).groups()
        col = 0
        for ch in letters:
            col = col * 26 + ord(ch) - 64
        for r, line in enumerate(values):
            while len(self.grid) < int(number) + r:
                self.grid.append([])
            row = self.grid[int(number) - 1 + r]
            for c, v in enumerate(line):
                assert col + c <= self.col_count, "outside the grid"
                row += [""] * (col + c - len(row))
                row[col - 1 + c] = str(v)

    def update(self, range_name, values):
        self._put(range_name, values)

    def batch_update(self, cells, value_input_option):
        assert value_input_option == "RAW"
        for c in cells:
            self._put(c["range"], c["values"])

    def append_rows(self, rows, value_input_option, table_range):
        assert value_input_option == "RAW"
        self.grid += [[str(v) for v in r] for r in rows]

    def delete_rows(self, n):
        self.grid.pop(n - 1)


class FakeBook:
    url = "u"

    def __init__(self, sheets):
        self.sheets = {s.title: s for s in sheets}

    def open_by_key(self, _):
        return self

    def worksheets(self):
        return list(self.sheets.values())

    def add_worksheet(self, title, rows, cols):
        self.sheets[title] = FakeWorksheet(title, [], cols)
        return self.sheets[title]

    def values_batch_get(self, ranges):
        out = []
        for r in ranges:
            grid = self.sheets[r.split("!")[0].strip("'")].grid
            out.append({"values": copy.deepcopy(grid[:1] if "!" in r else grid)})
        return {"valueRanges": out}


def test_store_keeps_existing_sheet_data():
    old = [["Employee Email", "Employee Name", "Manager Email", "Active"],
           ["asha@thegermanemedia.com", "Asha", "boss@thegermanemedia.com", "Yes"]]
    book = FakeBook([FakeWorksheet(h.DIRECTORY, copy.deepcopy(old), 12)])
    store = h.SheetStore(book)
    grid = book.sheets[h.DIRECTORY].grid
    assert grid[0] == h.SCHEMA[h.DIRECTORY] and grid[1] == old[1]
    assert set(book.sheets) == set(h.SCHEMA)
    store.upsert(h.DIRECTORY, "Employee Email", [
        {"Employee Email": "Asha@thegermanemedia.com", "Phone": "91"},
        {"Employee Email": "new@thegermanemedia.com", "Employee Name": "=HYPERLINK(1)"}])
    data = h.Data(store.read_all())
    assert data.by_email["asha@thegermanemedia.com"].phone == "91"
    assert data.by_email["asha@thegermanemedia.com"].manager == "boss@thegermanemedia.com"
    assert len(data.employees) == 2 and data.holidays[date(2026, 12, 31)] == "New Year Eve"
    assert data.notify == [h.HR_EMAIL]
    h.SheetStore(book)  # a second start changes nothing
    assert len(book.sheets[h.HOLIDAYS].grid) == len(h.STARTING_HOLIDAYS) + 1


def test_variable_cycles():
    e = emp(joined=date(2026, 6, 17), variable="Half-Yearly")
    due = [(y, m) for y in (2026, 2027) for m in range(1, 13) if h.variable_period(e, y, m)]
    assert due == [(2026, 12), (2027, 6), (2027, 12)]
    assert h.variable_period(e, 2026, 12) == (date(2026, 6, 17), date(2026, 12, 16))
    e.variable_from = date(2026, 4, 1)
    assert h.variable_period(e, 2026, 10) and not h.variable_period(e, 2026, 12)
    assert [h.variable_cycle(x) for x in ("Half  Yearly", "HALF YEARLY", "YEARLY", "NO VARIABLE", "")] == \
        ["Half-Yearly", "Half-Yearly", "Yearly", "", ""]


def test_company_sheet_import():
    rows, warn = h.rows_from_import([
        {"NAME": "ASHA RAO", "BIRTHDAY": datetime(1995, 4, 9), "DATE OF JOINING": datetime(2023, 2, 7),
         "VARIABLE DISBURED ": "Half Yearly", "EMAIL": "asha@thegermanemedia.com", "DESIGNATION": "Ad Ops Lead",
         "TEAM": "AD OPS ", "REPORTING MANAGER": "boss@thegermanemedia.com"},
        {"NAME": "BALA K", "BIRTHDAY": datetime(2025, 12, 20), "DATE OF JOINING": "26/03/ 2024", "VARIABLE DISBURED ": "NO VARIABLE",
         "EMAIL": "Bala@thegermanemedia.com", "DESIGNATION": "Content Intern", "TEAM": "CONTENT ACQUISTION TEAM"}], [], date(2026, 12, 28))
    assert not warn
    assert rows[0]["Department"] == "Ad Operations" and rows[0]["Employment Type"] == h.FULL_TIME
    assert rows[0]["Variable Cycle"] == "Half-Yearly" and rows[0]["Manager Email"] == "boss@thegermanemedia.com"
    assert rows[1]["Date of Joining"] == "2024-03-26" and rows[1]["Employment Type"] == h.INTERN
    assert rows[1]["Date of Birth"] == "1904-12-20" and rows[1]["Variable Cycle"] == h.NO_VARIABLE
    bala = h.employee_from_row(rows[1])
    assert bala.shift[0].minute == 30 and h.occurs_on(bala.born, date(2026, 12, 20)) and bala.variable == ""


def test_select_employee_holidays():
    data = h.Data(MemoryStore(HOLIDAYS=[{"Date": "2027-03-22", "Holiday": "Holi"},
                                        {"Date": "2027-03-09", "Holiday": "Eid", "Applies To": "asha@thegermanemedia.com"},
                                        {"Date": "2027-04-15", "Holiday": "Ram Navami", "Applies To": h.SELECTED_ONLY}]).read_all())
    assert set(data.holidays_for("asha@thegermanemedia.com")) == {date(2027, 3, 22), date(2027, 3, 9)}
    assert set(data.holidays_for("bala@thegermanemedia.com")) == {date(2027, 3, 22)}


def run_at(store, *when):
    mail = FakeMailer()
    h.send_scheduled_emails(store, mail, datetime(*when))
    return mail.sent


def boss_team():
    boss = "boss@thegermanemedia.com"
    return [{"Employee Email": boss, "Employee Name": "Boss", "Active": "Yes", "Employment Type": h.FULL_TIME, "Date of Joining": "2020-03-01"},
            {"Employee Email": "asha@thegermanemedia.com", "Employee Name": "Asha", "Active": "Yes", "Employment Type": h.FULL_TIME,
             "Date of Joining": "2025-06-01", "Manager Email": boss, "Variable Cycle": "Half-Yearly", "Variable Amount": "25000"}]


def test_feedback_call_goes_to_manager_five_days_later():
    store = MemoryStore(DIRECTORY=boss_team())
    subjects = lambda sent: [(m["To"], m["Subject"]) for m in sent if "feedback" in m["Subject"]]
    assert subjects(run_at(store, 2026, 6, 5, 9)) == []
    assert subjects(run_at(store, 2026, 6, 6, 9)) == [("boss@thegermanemedia.com", "Please schedule a yearly feedback call with Asha")]
    assert subjects(run_at(store, 2026, 6, 7, 9)) == []


def test_missed_weekend_birthday_is_sent_as_belated():
    store = MemoryStore(DIRECTORY=directory())
    assert any("Belated" in m["Subject"] for m in run_at(store, 2026, 6, 3, 9))
    assert not run_at(store, 2026, 6, 4, 9)


def test_variable_email_on_the_23rd():
    import io
    from openpyxl import load_workbook
    store = MemoryStore(DIRECTORY=boss_team())
    assert not run_at(store, 2026, 12, 22, 9)
    sent = run_at(store, 2026, 12, 24, 9)  # nobody opened the portal on the 23rd
    assert [m["To"] for m in sent] == [h.HR_EMAIL] and "1 person" in sent[0]["Subject"]
    file = next(sent[0].iter_attachments())
    ws = load_workbook(io.BytesIO(file.get_content())).active
    assert [c.value for c in ws[2]][1] == "Asha" and ws[2][8].value == 25000
    assert not run_at(store, 2026, 12, 25, 9)
    assert "0 people" in run_at(store, 2027, 1, 23, 9)[0]["Subject"]


def test_month_end_report():
    import io
    from openpyxl import load_workbook
    mail = "asha@thegermanemedia.com"
    store = MemoryStore(
        DIRECTORY=boss_team(), SETTINGS=[{"Key": h.SET_TRACK, "Value": "2026-06-24"}, {"Key": h.SET_START, "Value": "2026-06-01"}],
        DAILY=[{"Employee Email": mail, "Date": "2026-06-24", "Check In": "10:40:00", "Check Out": "19:40:00"}],
        LEAVES=[{"Request ID": "1", "Employee Email": mail, "Employee Name": "Asha", "From": "2026-06-25", "To": "2026-06-25",
                 "Days": 1, "Status": "Approved", "Paid Days": 1, "Reason": "=1+1", "Leave Type": h.CASUAL},
                {"Request ID": "2", "Employee Email": mail, "Employee Name": "Asha", "From": "2026-06-26", "To": "2026-06-26",
                 "Days": 1, "Status": "Rejected", "Leave Type": h.CASUAL}])
    report = lambda sent: [m for m in sent if "Attendance report" in m["Subject"]]
    assert not report(run_at(store, 2026, 6, 30, 19))
    sent = report(run_at(store, 2026, 6, 30, 20, 10))
    assert len(sent) == 1 and sent[0]["To"] == h.HR_EMAIL
    assert not report(run_at(store, 2026, 7, 1, 9))
    book = load_workbook(io.BytesIO(next(sent[0].iter_attachments()).get_content()))
    rows = [r for r in book["Absences and leave"].iter_rows(values_only=True) if r[0] == "Asha"]
    assert [(r[2][:11], r[4], r[5], r[6]) for r in rows] == [
        ("Thu, 25 Jun", "On leave", "Approved", "Paid"), ("Fri, 26 Jun", "Absent", "Rejected", "LOP"),
        ("Mon, 29 Jun", "Absent", "No request", "LOP"), ("Tue, 30 Jun", "Absent", "No request", "LOP")]
    assert book["Absences and leave"]["H2"].data_type != "f"
    assert [r[4:6] for r in book["Late check-ins"].iter_rows(values_only=True, min_row=2)] == [("10:40 AM", 40)]
    asha = next(r for r in book["Summary"].iter_rows(values_only=True) if r[1] == "Asha")
    assert asha[3:10] == (5, 1, 1, 0, 3, 3, 1)


def test_month_end_report_waits_for_the_attendance_start_date():
    store = MemoryStore(DIRECTORY=boss_team(), SETTINGS=[{"Key": h.SET_TRACK, "Value": "2026-07-01"}])
    assert not [m for m in run_at(store, 2026, 6, 30, 21) if "Attendance" in m["Subject"]]


def test_probation_and_pending_reminders():
    team = boss_team() + [{"Employee Email": "new@thegermanemedia.com", "Employee Name": "New", "Active": "Yes", "Employment Type": h.FULL_TIME,
                           "Date of Joining": "2026-03-20", "Manager Email": "boss@thegermanemedia.com"}]
    store = MemoryStore(DIRECTORY=team, LEAVES=[{"Request ID": "9", "Employee Email": "new@thegermanemedia.com", "Employee Name": "New",
                        "From": "2026-07-01", "To": "2026-07-01", "Days": 1, "Status": "Pending", "Approver Email": "boss@thegermanemedia.com",
                        "Submitted At": "2026-06-08 10:00:00"}])
    sent = run_at(store, 2026, 6, 10, 9)
    assert sorted((m["To"], m["Subject"][:15]) for m in sent if "robation" in m["Subject"]) == [
        ("boss@thegermanemedia.com", "New's probation"), (h.HR_EMAIL, "New's probation")]
    assert [m["To"] for m in sent if "Reminder" in m["Subject"]] == ["boss@thegermanemedia.com"]
    assert not run_at(store, 2026, 6, 11, 9)


def test_last_working_day_ends_access():
    row = {"Employee Email": "a@thegermanemedia.com", "Active": "Yes", "Last Working Day": "2020-01-01"}
    assert not h.employee_from_row(row).active
