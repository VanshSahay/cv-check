"""Parsing tests against real API payloads captured from the live site.

Fixtures in tests/fixtures/ were saved with `cv-check check --dump`.
"""

import json
from datetime import date
from pathlib import Path

from cybervidya_checker.attendance import (
    DayReport,
    Lecture,
    _norm_time,
    fetch_attendance_totals,
    fetch_day_report,
    parse_calendar,
    unseen_absences,
    week_range,
)

FIXTURES = Path(__file__).parent / "fixtures"

CALENDAR = json.loads((FIXTURES / "calendar.json").read_text())      # week of 17–23 Aug 2026
COURSES = json.loads((FIXTURES / "courses.json").read_text())        # course list endpoint

# Crafted from the documented percentage-endpoint shape
# (POST /attendance/schedule/student/course/attendance/percentage).
PERCENTAGE_PRESENT = {
    "data": [
        {
            "courseName": "IT317E-DevOps Engineering",
            "lectureList": [
                {"planLecDate": "2026-08-20", "timeSlot": "10:50 AM - 11:40 AM",
                 "attendance": "PRESENT"},
                {"planLecDate": "2026-08-19", "timeSlot": "09:10 AM - 10:00 AM",
                 "attendance": "ABSENT"},
            ],
        }
    ]
}

PERCENTAGE_ABSENT = {
    "data": [
        {
            "courseName": "CS311L-Software Engineering and Design Principles",
            "lectureList": [
                {"planLecDate": "2026-08-20", "timeSlot": "02:20 PM - 03:10 PM",
                 "attendance": "ABSENT"},
            ],
        }
    ]
}


class StubClient:
    """Offline stand-in for ApiClient serving the real fixtures.

    The percentage endpoint is keyed by courseId: components whose course has
    no entry get an empty lectureList, mirroring the live API.
    """

    def __init__(self, courses, percentage_by_course, calendar):
        self._courses = courses
        self._percentage_by_course = percentage_by_course
        self._calendar = calendar

    def get(self, path, **kwargs):
        if "course/component/student" in path:
            return self._courses
        if "schedule/class" in path:
            return self._calendar
        raise AssertionError(f"unexpected GET {path}")

    def post(self, path, json_body=None, **kwargs):
        if "percentage" in path:
            return self._percentage_by_course.get(json_body["courseId"], {"data": []})
        raise AssertionError(f"unexpected POST {path}")


def test_week_range():
    assert week_range(date(2026, 8, 20)) == ("2026-08-17", "2026-08-23")
    assert week_range(date(2026, 8, 23)) == ("2026-08-17", "2026-08-23")  # Sunday


def test_norm_time_variants():
    assert _norm_time("20/08/2026 : 02:20 PM - 03:10 PM") == "02:20 PM-03:10 PM"
    assert _norm_time("02:20 PM - 03:10 PM") == "02:20 PM-03:10 PM"
    assert _norm_time("9:10 AM-10:00 AM") == "09:10 AM-10:00 AM"
    assert _norm_time("no time here") == "no time here"


def test_lecture_is_absent():
    assert Lecture("x", "t", "2026-08-20", "PRESENT").is_absent is False
    assert Lecture("x", "t", "2026-08-20", "ABSENT").is_absent is True
    assert Lecture("x", "t", "2026-08-20", "absent").is_absent is True
    assert Lecture("x", "t", "2026-08-20", "A").is_absent is True
    assert Lecture("x", "t", "2026-08-20", "").is_absent is False


def test_parse_calendar_real_fixture():
    lectures = parse_calendar(CALENDAR, date(2026, 8, 20))  # Thursday
    assert len(lectures) == 6
    codes = {l.course_code for l in lectures}
    assert codes == {"CS311L", "IT208B", "CS313P", "IT317E"}
    times = {_norm_time(l.time_slot) for l in lectures}
    assert "02:20 PM-03:10 PM" in times
    assert "10:50 AM-11:40 AM" in times


def test_parse_calendar_other_day_is_empty():
    assert parse_calendar(CALENDAR, date(2026, 8, 25)) == []  # Tuesday, next week


ONE_COURSE = {
    "data": {"attendanceCourseComponentInfoList": [
        {"courseId": 649, "courseName": "DevOps Engineering", "courseCode": "IT317E",
         "attendanceCourseComponentNameInfoList": [
             {"courseComponentId": 662, "componentName": "THEORY"}]}]}
}


def test_fetch_components_parses_real_fixture():
    from cybervidya_checker.attendance import fetch_components

    courses = fetch_components(StubClient(COURSES, {}, CALENDAR))
    assert len(courses) == 10
    first = courses[0]
    assert first["courseId"] == 649
    assert first["courseCode"] == "HS203L"
    assert first["components"][0] == {"courseComponentId": 662, "componentName": "THEORY"}


def test_day_report_present_and_unmarked():
    cfg = type("Cfg", (), {"student_id": 2483})()
    report = fetch_day_report(
        StubClient(ONE_COURSE, {649: PERCENTAGE_PRESENT}, CALENDAR), cfg, date(2026, 8, 20)
    )
    assert isinstance(report, DayReport)
    assert len(report.known) == 1
    lec = report.known[0]
    # courseCode prefix in the percentage courseName is enriched from the schedule
    assert lec.subject == "DevOps Engineering (IT317E)"
    assert lec.status == "PRESENT"
    assert not lec.is_absent
    # 6 scheduled Thursday lectures minus the one marked = 5 unmarked
    assert len(report.unmarked) == 5
    assert "10:50 AM-11:40 AM" not in {_norm_time(l.time_slot) for l in report.unmarked}
    assert report.present == [lec] and report.absent == []


def test_day_report_absent_flags():
    cfg = type("Cfg", (), {"student_id": 2483})()
    report = fetch_day_report(
        StubClient(ONE_COURSE, {649: PERCENTAGE_ABSENT}, CALENDAR), cfg, date(2026, 8, 20)
    )
    assert len(report.absent) == 1
    assert report.absent[0].is_absent
    assert report.absent[0].subject == "Software Engineering and Design Principles (CS311L)"


# A full-semester lecture list for one component — the shape the percentage
# endpoint returns, covering multiple dates (what `cv-check total` sums).
PERCENTAGE_SEMESTER = {
    "data": [
        {"courseName": "IT317E-DevOps Engineering",
         "lectureList": [
             {"planLecDate": "2026-08-19", "timeSlot": "09:10 AM - 10:00 AM",
              "attendance": "PRESENT"},
             {"planLecDate": "2026-08-20", "timeSlot": "10:50 AM - 11:40 AM",
              "attendance": "PRESENT"},
             {"planLecDate": "2026-08-21", "timeSlot": "10:50 AM - 11:40 AM",
              "attendance": "PRESENT"},
             {"planLecDate": "2026-08-24", "timeSlot": "09:10 AM - 10:00 AM",
              "attendance": "ABSENT"},
             {"planLecDate": "2026-08-25", "timeSlot": "10:50 AM - 11:40 AM",
              "attendance": ""},  # scheduled, not marked yet
         ]}
    ]
}


def test_fetch_attendance_totals_sums_all_dates():
    cfg = type("Cfg", (), {"student_id": 2483})()
    totals = fetch_attendance_totals(
        StubClient(ONE_COURSE, {649: PERCENTAGE_SEMESTER}, CALENDAR), cfg
    )
    assert len(totals) == 1
    t = totals[0]
    assert t.course_code == "IT317E"
    assert t.present == 3 and t.absent == 1 and t.unmarked == 1
    assert t.marked == 4
    assert t.percent == 75.0  # 3/4 marked present


def test_fetch_attendance_totals_unmarked_only_has_no_percent():
    cfg = type("Cfg", (), {"student_id": 2483})()
    totals = fetch_attendance_totals(StubClient(ONE_COURSE, {}, CALENDAR), cfg)
    assert len(totals) == 1
    assert totals[0].marked == 0
    assert totals[0].percent is None


def test_unseen_absences_reports_each_absence_once():
    """Watch mode must notify each absence exactly once across repeated polls."""
    report = DayReport(date(2026, 8, 20), known=[
        Lecture("Software Engineering and Design Principles (CS311L)",
                "02:20 PM - 03:10 PM", "2026-08-20", "ABSENT")])
    new, seen = unseen_absences(report, set())
    assert [l.subject for l in new] == ["Software Engineering and Design Principles (CS311L)"]
    new_again, seen_again = unseen_absences(report, seen)
    assert new_again == []
    assert seen_again == seen


def test_unseen_absences_ignores_present_and_distinct_slots():
    report = DayReport(date(2026, 8, 20), known=[
        Lecture("A", "09:10 AM - 10:00 AM", "2026-08-20", "PRESENT"),
        Lecture("A", "10:00 AM - 10:50 AM", "2026-08-20", "ABSENT"),
    ])
    new, _ = unseen_absences(report, set())
    assert len(new) == 1 and new[0].time_slot == "10:00 AM - 10:50 AM"
