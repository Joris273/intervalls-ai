"""Tests für den Trainingsplan-Export (geplante Workouts aus dem Intervals.icu-Kalender).

Das Fixture bildet einen Kalendereintrag nach, wie Intervals.icu ihn über
`/athlete/{id}/events` liefert: Kategorie `WORKOUT`, strukturiert als `workout_doc`
mit verschachtelten Wiederholungen, Rampen und Prozentzielen.
"""
from datetime import date, datetime

import pytest

import export_support
import training_plan as plan
from intervals_api import build_profile

# FTP 280 W, LTHR Rad 165 / Lauf 172, HFmax 185, Schwellen-Pace 4:30/km.
# Schwellen wie aus `parse_athlete_settings` — seit v1.4 kommen FTP und Lauf-Pace
# ausschliesslich aus Intervals.icu, nicht mehr aus den Einstellungen.
PROFILE = build_profile(
    {"max_hr": "185"},
    {"cycling": {"ftp": 280, "ftp_outdoor": 280, "ftp_indoor": 280, "lthr": 165,
                 "power_zones": [55, 75, 90, 105, 120, 150, 999],
                 "power_zone_names": ["Recovery", "Endurance", "Tempo", "Threshold",
                                      "VO2 Max", "Anaerobic", "Neuromuscular"],
                 "hr_zones": [130, 150, 160, 170, 185]},
     "running": {"lthr": 172, "threshold_speed": 1000.0 / 270}},
)


def sweetspot_event(**overrides):
    event = {
        "id": 101,
        "category": "WORKOUT",
        "start_date_local": "2026-09-30T00:00:00",
        "type": "VirtualRide",
        "name": "Sweetspot 3x10",
        "description": "Warmup\n- 10m ramp 50-75%\n\n3x\n- 10m 90% 90rpm\n- 5m 55%",
        "moving_time": 3600,
        "icu_training_load": 72,
        "icu_intensity": 82.1,
        "joules": 850000,
        "indoor": True,
        "target": "POWER",
        "workout_doc": {
            "ftp": 280,
            "steps": [
                {"warmup": True, "ramp": True, "duration": 600,
                 "power": {"start": 50, "end": 75, "units": "%ftp"}},
                {"reps": 3, "text": "Sweetspot", "steps": [
                    {"duration": 600, "power": {"value": 90, "units": "%ftp"},
                     "cadence": {"value": 90, "units": "rpm"}},
                    {"duration": 300, "power": {"value": 55, "units": "%ftp"}},
                ]},
                {"cooldown": True, "duration": 300, "power": {"value": 50, "units": "%ftp"}},
            ],
            "zoneTimes": [{"id": "Z1", "secs": 900}, {"id": "Z2", "secs": 600},
                          {"id": "Z3", "secs": 300}, {"id": "Z4", "secs": 1800},
                          {"id": "SS", "secs": 1800}],
        },
    }
    event.update(overrides)
    return event


# =========================================================================
# Auswahl
# =========================================================================

def test_only_workouts_in_the_window_are_selected():
    events = [
        sweetspot_event(id=1, start_date_local="2026-10-02T00:00:00"),
        sweetspot_event(id=2, category="NOTE"),
        sweetspot_event(id=3, category="RACE_A"),
        sweetspot_event(id=4, start_date_local="2026-09-28T00:00:00"),   # gestern
        sweetspot_event(id=5, start_date_local="2026-10-13T00:00:00"),   # nach dem Fenster
        sweetspot_event(id=6, start_date_local="2026-09-29T06:00:00"),   # heute
        "kein dict",
    ]
    selected = plan.select_planned_workouts(events, "2026-09-29", "2026-10-12")
    assert [e["id"] for e in selected] == [6, 1]


def test_category_comparison_ignores_case():
    events = [sweetspot_event(category="workout")]
    assert plan.select_planned_workouts(events, "2026-09-01", "2026-10-31")


# =========================================================================
# Schritte & Ziele
# =========================================================================

def test_nested_repeats_are_flattened_with_start_times():
    workout = plan.extract_planned_workout(sweetspot_event(), PROFILE)
    rows = workout["steps"]

    assert [r["number"] for r in rows] == ["1", "2", "2.1", "2.2", "3"]
    block = rows[1]
    assert block["is_block"] and block["label"] == "3× Wiederholung"
    assert block["length"] == "45min"
    assert "je Durchgang 15min" in block["note"] and "Sweetspot" in block["note"]
    # Unterschritte starten mit dem ersten Durchgang, der Cool-down nach allen dreien.
    assert rows[2]["start_sec"] == 600
    assert rows[3]["start_sec"] == 1200
    assert rows[4]["start_sec"] == 600 + 3 * 900


def test_percent_ftp_becomes_watts_and_ramps_keep_direction():
    rows = plan.extract_planned_workout(sweetspot_event(), PROFILE)["steps"]
    assert rows[0]["relative"] == "50→75% FTP"
    assert rows[0]["absolute"] == "140→210 W"
    assert rows[0]["label"] == "Warm-up"
    assert rows[2]["absolute"] == "252 W"
    assert rows[2]["cadence"] == "90 rpm"
    assert rows[3]["label"] == "Erholung"


def test_workout_ftp_wins_over_profile():
    """Das workout_doc trägt die FTP, mit der Intervals.icu das Workout berechnet hat."""
    event = sweetspot_event()
    event["workout_doc"]["ftp"] = 300
    rows = plan.extract_planned_workout(event, PROFILE)["steps"]
    assert rows[2]["absolute"] == "270 W"


def test_profile_ftp_is_the_fallback():
    event = sweetspot_event()
    del event["workout_doc"]["ftp"]
    rows = plan.extract_planned_workout(event, PROFILE)["steps"]
    assert rows[2]["absolute"] == "252 W"


def test_resolved_values_from_the_api_take_precedence():
    step = {"duration": 60, "power": {"value": 120, "units": "%mmp"}, "_power": {"value": 410}}
    targets = plan.format_step_targets(step, {"ftp": 280}, {})
    assert targets["relative"] == "120% MMP"
    assert targets["absolute"] == "410 W"


@pytest.mark.parametrize("spec,expected", [
    ({"start": 70, "end": 80, "units": "%lthr"}, "116–132 bpm"),
    ({"value": 80, "units": "%hr"}, "148 bpm"),
    ({"value": 140, "units": "bpm"}, "140 bpm"),
])
def test_heart_rate_targets(spec, expected):
    refs = {"lthr": 165, "max_hr": 185}
    assert plan.format_step_targets({"hr": spec}, refs, {})["absolute"] == expected


def test_pace_target_becomes_minutes_per_km():
    refs = {"threshold_speed": 1000 / 270}          # 4:30/km
    targets = plan.format_step_targets({"pace": {"value": 100, "units": "%pace"}}, refs, {})
    assert targets["relative"] == "100% Schwellen-Pace"
    assert targets["absolute"] == "4:30/km"


def test_zone_targets_use_profile_zones():
    workout_refs = {"ftp": 280}
    bounds = plan._profile_zone_bounds(PROFILE, "cycling", workout_refs)
    targets = plan.format_step_targets({"power": {"start": 2, "end": 3, "units": "power_zone"}},
                                       workout_refs, bounds)
    assert targets["relative"] == "Z2–Z3"
    assert targets["absolute"] == "154–252 W"


def test_power_zones_without_ftp_are_not_invented():
    """Ohne Bezugswert blieben Prozentgrenzen stehen und würden als Watt ausgegeben."""
    bounds = plan._profile_zone_bounds(PROFILE, "running", {"ftp": None})
    assert bounds["power"] == {}


def test_unknown_units_are_passed_through_not_guessed():
    targets = plan.format_step_targets({"power": {"value": 7, "units": "rpe"}}, {"ftp": 280}, {})
    assert targets["relative"] == "7 rpe"
    assert targets["absolute"] == ""


def test_distance_steps_leave_later_start_times_open():
    steps = [{"distance": 400, "pace": {"value": 105, "units": "%pace"}},
             {"duration": 120, "hr": {"value": 70, "units": "%lthr"}}]
    rows = plan.flatten_workout_steps(steps, {"lthr": 170, "threshold_speed": 4.0})
    assert rows[0]["length"] == "400 m"
    assert rows[1]["start_sec"] is None


def test_freeride_and_text_cues():
    steps = [{"freeride": True, "duration": 1800, "text": "Locker rollen | Gruppe"},
             {"duration": 30, "maxeffort": True}]
    rows = plan.flatten_workout_steps(steps, {"ftp": 280})
    assert rows[0]["label"] == "Freie Fahrt"
    assert "Locker rollen" in rows[0]["note"]
    assert rows[1]["label"] == "Maximalbelastung"
    assert plan.compact_structure(steps, {"ftp": 280}).startswith("30min frei")


def test_compact_structure():
    workout = plan.extract_planned_workout(sweetspot_event(), PROFILE)
    assert workout["structure"] == "10min 140→210 W · 3× (10min 252 W / 5min 154 W) · 5min 140 W"


# =========================================================================
# Einzelnes Workout
# =========================================================================

def test_extract_basic_fields():
    workout = plan.extract_planned_workout(sweetspot_event(start_date_local="2026-09-30T17:45:00"),
                                           PROFILE)
    assert workout["date"] == "2026-09-30"
    assert workout["weekday"] == "Mi"
    assert workout["time"] == "17:45"
    assert workout["sport"] == "cycling"
    assert workout["training_load"] == 72
    assert workout["intensity_factor"] == pytest.approx(0.821)
    assert workout["work_kj"] == 850
    assert workout["indoor"] is True
    assert workout["zone_times"]["power"]["Z4"] == 1800


def test_midnight_is_not_shown_as_a_time():
    """Kalendereinträge ohne Uhrzeit stehen auf 00:00 — das ist keine Startzeit."""
    assert plan.extract_planned_workout(sweetspot_event(), PROFILE)["time"] == ""


def test_workout_without_structure_keeps_its_description():
    event = {"id": 7, "category": "WORKOUT", "start_date_local": "2026-10-03T00:00:00",
             "type": "Ride", "name": "Freie Ausfahrt", "description": "Einfach rollen."}
    workout = plan.extract_planned_workout(event, PROFILE)
    assert workout["steps"] == []
    md = plan.build_plan_markdown([workout], PROFILE, "2026-09-29", "2026-10-12")
    assert "Einfach rollen." in md
    assert "Kein strukturierter Ablauf" in md


def test_duration_falls_back_to_the_steps():
    event = sweetspot_event()
    del event["moving_time"]
    assert plan.extract_planned_workout(event, PROFILE)["duration_sec"] == 600 + 2700 + 300


def test_running_workout_uses_running_references():
    event = {"id": 8, "category": "WORKOUT", "start_date_local": "2026-10-02T00:00:00",
             "type": "Run", "name": "Schwelle",
             "workout_doc": {"steps": [{"duration": 1200, "pace": {"value": 100, "units": "%pace"}}]}}
    workout = plan.extract_planned_workout(event, PROFILE)
    assert workout["sport"] == "running"
    assert workout["refs"]["lthr"] == 172
    assert workout["steps"][0]["absolute"] == "4:30/km"


# =========================================================================
# Markdown
# =========================================================================

def _markdown(events, **kwargs):
    workouts = [plan.extract_planned_workout(e, PROFILE) for e in events]
    return plan.build_plan_markdown(workouts, PROFILE, "2026-09-29", "2026-10-12",
                                    generated_at=datetime(2026, 9, 29, 8, 0), **kwargs)


def test_markdown_contains_overview_and_details():
    md = _markdown([sweetspot_event()])
    assert "Zeitraum: 2026-09-29 bis 2026-10-12 (14 Tage)" in md
    assert "Geplante Workouts: 1" in md
    assert "## 🗓 Übersicht" in md
    assert "| 2.1 | 0:10:00 | ↳ Belastung | 10min | 90% FTP | 252 W | 90 rpm | - |" in md
    assert "Z4 Threshold" in md and "252–294 W" in md
    assert "*SS (überlappt)*" in md
    assert "```text" in md and "10m ramp 50-75%" in md


def test_markdown_tables_are_not_broken_by_pipes():
    md = _markdown([sweetspot_event(name="Sweetspot | TrainerDay")])
    assert "Sweetspot / TrainerDay" in md
    reference_row = next(line for line in md.splitlines() if "**Bezugswerte**" in line)
    assert reference_row.count("|") == 5


def test_empty_window_still_produces_a_file():
    """Ohne Datei bliebe in Drive der alte Plan stehen und gälte als aktuell."""
    md = _markdown([])
    assert "Keine geplanten Workouts" in md
    assert "2026-09-29" in md and "2026-10-12" in md


def test_description_cannot_close_the_code_block():
    md = _markdown([sweetspot_event(description="a\n```\nb")])
    body = md.split("```text", 1)[1]
    assert body.count("```") == 1


# =========================================================================
# Ablauf (export_support)
# =========================================================================

class FakeApi:
    def __init__(self, events=None, error=None):
        self.events = events or []
        self.error = error
        self.calls = []

    def fetch_planned_events(self, session, athlete_id, oldest, newest, log_cb=None):
        self.calls.append((athlete_id, oldest, newest))
        if self.error:
            raise self.error
        return self.events


@pytest.mark.parametrize("value,expected", [
    ("14", 14), (21, 21), ("7", 7), ("28", 28), ("", 14), (None, 14), ("5", 14), ("abc", 14),
])
def test_normalize_plan_days(value, expected):
    assert export_support.normalize_plan_days(value) == expected


def test_plan_window_includes_today():
    assert export_support.plan_window(14, date(2026, 9, 29)) == ("2026-09-29", "2026-10-12")
    assert export_support.plan_window(7, date(2026, 12, 28)) == ("2026-12-28", "2027-01-03")


def test_export_training_plan_filters_and_counts():
    api = FakeApi([sweetspot_event(), sweetspot_event(id=2, category="NOTE")])
    md, count = export_support.export_training_plan(api, None, "i42", PROFILE, 14,
                                                    today=date(2026, 9, 29))
    assert count == 1
    assert api.calls == [("i42", "2026-09-29", "2026-10-12")]
    assert "Sweetspot 3x10" in md


def test_export_training_plan_passes_errors_on():
    """Ob ein fehlender Plan den Export kippt, entscheidet der Aufrufer."""
    api = FakeApi(error=RuntimeError("offline"))
    with pytest.raises(RuntimeError):
        export_support.export_training_plan(api, None, "i42", PROFILE, 14)


def test_step_labels_three_levels_per_reference():
    """W15: 70 % FTP ist Grundlage, nicht Belastung; Grenzen je Bezugsgrösse."""
    label = plan.step_intensity_label
    assert label(50, "%ftp") == "Erholung"
    assert label(65, "%ftp") == "Grundlage"
    assert label(70, "%ftp") == "Grundlage"
    assert label(76, "%ftp") == "Belastung"
    assert label(80, "%lthr") == "Grundlage"
    assert label(90, "%lthr") == "Belastung"
    assert label(85, "%pace") == "Grundlage"
    assert label(95, "%pace") == "Belastung"
