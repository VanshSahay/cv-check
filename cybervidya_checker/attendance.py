"""Attendance endpoints: course list, per-lecture status, schedule cross-check.

Attendance data:
  * POST /attendance/schedule/student/course/attendance/percentage per course
    component returns lectureList[] with planLecDate (ISO), timeSlot and
    attendance: PRESENT/ABSENT — the only endpoint with per-lecture status.
  * GET /student/schedule/class?weekStartDate=..&weekEndDate=.. returns the
    week's schedule (lectureDate DD/MM/YYYY, no status) — used to flag
    lectures that are scheduled but not marked yet.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from .api import ApiClient, ApiError

log = logging.getLogger(__name__)

COURSES_PATH = "/attendance/course/component/student"
PERCENTAGE_PATH = "/attendance/schedule/student/course/attendance/percentage"
CALENDAR_PATH = "/student/schedule/class"

ABSENT_STATUSES = ("a", "ab", "absent", "abs")


@dataclass
class Lecture:
    """One lecture with its marked status ("" = not marked yet)."""

    subject: str
    time_slot: str
    date: str  # ISO yyyy-mm-dd
    status: str = ""
    course_code: str = ""

    @property
    def is_absent(self) -> bool:
        s = self.status.strip().lower()
        return s in ABSENT_STATUSES or "absent" in s


@dataclass
class DayReport:
    """Everything known about one day's lectures."""

    day: date
    known: list[Lecture] = field(default_factory=list)     # marked PRESENT/ABSENT
    unmarked: list[Lecture] = field(default_factory=list)  # scheduled but no status yet

    @property
    def present(self) -> list[Lecture]:
        return [l for l in self.known if not l.is_absent]

    @property
    def absent(self) -> list[Lecture]:
        return [l for l in self.known if l.is_absent]

    @property
    def is_empty(self) -> bool:
        return not self.known and not self.unmarked


@dataclass
class SubjectTotal:
    """Total marked attendance for one course (all components summed)."""

    course_code: str
    course_name: str
    present: int = 0
    absent: int = 0
    unmarked: int = 0

    @property
    def marked(self) -> int:
        return self.present + self.absent

    @property
    def percent(self) -> float | None:
        """Share of marked lectures present, or None if nothing is marked yet."""
        if not self.marked:
            return None
        return 100.0 * self.present / self.marked


# ---------------------------------------------------------------- fetching

def week_range(today: date) -> tuple[str, str]:
    """Monday–Sunday ISO range for the week containing `today`."""
    monday = today - timedelta(days=today.weekday())
    return monday.isoformat(), (monday + timedelta(days=6)).isoformat()


def _dump(name: str, payload) -> None:
    with open(name, "w") as f:
        json.dump(payload, f, indent=2, default=str)
    log.info("saved %s", name)


def fetch_calendar(client: ApiClient, today: date, dump: bool = False) -> dict:
    """The week's schedule — lectureDate DD/MM/YYYY, no attendance status."""
    ws, we = week_range(today)
    path = f"{CALENDAR_PATH}?weekStartDate={ws}&weekEndDate={we}"
    log.debug("GET %s", path)
    payload = client.get(path)
    if dump:
        _dump("dump_calendar.json", payload)
    return payload


def fetch_components(client: ApiClient, dump: bool = False) -> list[dict]:
    """The student's course list:
    [{courseId, courseName, courseCode, components:[{courseComponentId, componentName}]}]."""
    payload = client.get(COURSES_PATH)
    if dump:
        _dump("dump_my_attendance.json", payload)
    out = []
    for comp in payload.get("data", {}).get("attendanceCourseComponentInfoList") or []:
        out.append(
            {
                "courseId": comp.get("courseId"),
                "courseName": comp.get("courseName"),
                "courseCode": comp.get("courseCode"),
                "components": [
                    {"courseComponentId": c.get("courseComponentId"),
                     "componentName": c.get("componentName")}
                    for c in comp.get("attendanceCourseComponentNameInfoList") or []
                ],
            }
        )
    return out


def fetch_component_lectures(
    client: ApiClient, student_id: int, course_id: int, comp_id: int, dump: bool = False
) -> list[Lecture]:
    """Per-lecture records (all dates) for one course component."""
    payload = client.post(
        PERCENTAGE_PATH,
        json_body={
            "studentId": student_id,
            "sessionId": None,
            "courseId": course_id,
            "courseCompId": comp_id,
        },
    )
    if dump:
        _dump("dump_percentage.json", payload)
    lectures: list[Lecture] = []
    for item in payload.get("data") or []:
        name = item.get("courseName") or "?"
        for lec in item.get("lectureList") or []:
            lectures.append(
                Lecture(
                    subject=str(name),
                    time_slot=str(lec.get("timeSlot") or ""),
                    date=str(lec.get("planLecDate") or ""),
                    status=str(lec.get("attendance") or ""),
                )
            )
    return lectures


def fetch_attendance_totals(
    client: ApiClient, cfg, dump: bool = False
) -> list[SubjectTotal]:
    """Total attendance per course across all components and all dates.

    The percentage endpoint returns every lecture the portal has on record
    per component, so totals come straight from the same payload the day
    report enriches from — no extra API surface.
    """
    totals: dict[str, SubjectTotal] = {}
    for course in fetch_components(client, dump=dump):
        code = str(course["courseCode"])
        total = totals.setdefault(code, SubjectTotal(code, str(course["courseName"])))
        for comp in course["components"]:
            for l in fetch_component_lectures(
                client, cfg.student_id, course["courseId"],
                comp["courseComponentId"], dump=dump,
            ):
                if l.is_absent:
                    total.absent += 1
                elif l.status.strip():
                    total.present += 1
                else:
                    total.unmarked += 1
    # subjects at risk first (percent ascending, unmarked-last)
    return sorted(totals.values(), key=lambda t: (t.percent is None, t.percent or 0.0))


# ---------------------------------------------------------------- parsing

def _norm_time(t: str) -> str:
    """Normalize '20/08/2026 : 02:20 PM - 03:10 PM' and '02:20 PM - 03:10 PM'
    to '02:20 PM-03:10 PM' for cross-endpoint matching (hours zero-padded)."""
    m = re.search(r"(\d{1,2}):(\d{2})\s*(AM|PM)\s*-\s*(\d{1,2}):(\d{2})\s*(AM|PM)", t, re.I)
    if m:
        def slot(h: str, mm: str, ap: str) -> str:
            return f"{int(h):02d}:{mm} {ap.upper()}"
        return slot(*m.group(1, 2, 3)) + "-" + slot(*m.group(4, 5, 6))
    return t.strip()


def parse_calendar(payload: dict, today: date) -> list[Lecture]:
    """Extract today's scheduled lectures from the week's schedule payload."""
    items = payload.get("data") or []
    iso = today.isoformat()
    out: list[Lecture] = []
    for it in items:
        # lectureDate arrives as DD/MM/YYYY
        d = str(it.get("lectureDate") or "")
        try:
            d = datetime.strptime(d, "%d/%m/%Y").date().isoformat()
        except ValueError:
            pass
        if d == iso:
            out.append(
                Lecture(
                    subject=str(it.get("courseName") or "?"),
                    course_code=str(it.get("courseCode") or ""),
                    time_slot=str(it.get("dateTime") or it.get("start") or ""),
                    date=iso,
                )
            )
    return out


# ---------------------------------------------------------------- report

def fetch_day_report(
    client: ApiClient, cfg, day: date, dump: bool = False, verbose: bool = False
) -> DayReport:
    """Build the day's report: marked lectures from the percentage endpoint,
    plus scheduled-but-unmarked lectures from the calendar cross-check.

    The cross-check matches by time slot (subject naming differs between
    endpoints) and enriches marked rows with full course names from the
    schedule. A calendar failure only drops the 'unmarked' column — the
    marked attendance is never lost.
    """
    report = DayReport(day=day)
    components = fetch_components(client, dump=dump)
    for course in components:
        for comp in course["components"]:
            lectures = fetch_component_lectures(
                client, cfg.student_id, course["courseId"],
                comp["courseComponentId"], dump=dump,
            )
            report.known.extend(l for l in lectures if l.date == day.isoformat())
    if verbose:
        log.info("%d marked lectures today from %d courses", len(report.known), len(components))

    try:
        scheduled = parse_calendar(fetch_calendar(client, day, dump=dump), day)
    except ApiError as e:
        log.warning("calendar cross-check skipped: %s", e)
        scheduled = []

    marked_times = {_norm_time(l.time_slot) for l in report.known}
    report.unmarked = [s for s in scheduled if _norm_time(s.time_slot) not in marked_times]

    code_to_name = {s.course_code: s.subject for s in scheduled if s.course_code}
    for l in report.known:
        code = l.subject.split("-", 1)[0]
        if code in code_to_name:
            l.subject = f"{code_to_name[code]} ({code})"
    return report


# ---------------------------------------------------------------- watch state

def _absence_key(l: Lecture) -> str:
    return f"{l.date}|{l.subject}|{l.time_slot}"


def unseen_absences(report: DayReport, seen: set[str]) -> tuple[list[Lecture], set[str]]:
    """Absences in `report` not yet in `seen`.

    Returns (new absences, updated seen). Used by watch mode so each absence
    triggers exactly one notification even though polls repeat.
    """
    new = [l for l in report.absent if _absence_key(l) not in seen]
    return new, seen | {_absence_key(l) for l in report.absent}
