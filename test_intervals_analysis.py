"""Unit-Tests für die reine Auswerte-Logik (intervals_analysis).

Bewusst ohne customtkinter/Display: nur das Analyse-Modul wird importiert, daher
laufen die Tests headless (z.B. CI). Aufruf:
    python -m pytest intervalls_abruf/test_intervals_analysis.py -v
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(__file__))
import intervals_analysis as a


# --------------------------------------------------------------------------
# fmt_duration / is_unstructured_outdoor
# --------------------------------------------------------------------------
def test_fmt_duration():
    assert a.fmt_duration(5) == "5s"
    assert a.fmt_duration(59) == "59s"
    assert a.fmt_duration(60) == "1min"
    assert a.fmt_duration(3600) == "60min"


def test_is_unstructured_outdoor_by_type():
    assert a.is_unstructured_outdoor({"type": "Ride"}, []) is True
    assert a.is_unstructured_outdoor({"type": "GravelRide"}, [{"type": "WORK"}, {"type": "WORK"}]) is True


def test_is_unstructured_outdoor_by_structure():
    # Indoor mit >1 WORK-Lap = strukturiert → nicht "unstrukturiert"
    structured = [{"type": "WORK"}, {"type": "REST"}, {"type": "WORK"}]
    assert a.is_unstructured_outdoor({"type": "VirtualRide"}, structured) is False
    # 1 WORK-Lap = ein Block → unstrukturiert
    assert a.is_unstructured_outdoor({"type": "VirtualRide"}, [{"type": "WORK"}]) is True


# --------------------------------------------------------------------------
# compute_power_curve
# --------------------------------------------------------------------------
def test_compute_power_curve_basic():
    watts = list(range(10))  # 0..9
    pc = a.compute_power_curve(watts)
    # bestes 5-Sek-Fenster = 5+6+7+8+9 = 35 → /5 = 7
    assert pc["5s"] == 7
    # längere Dauern als der Stream existieren nicht
    assert "15s" not in pc


def test_compute_power_curve_handles_none():
    watts = [None, 100, None, 100, 100]  # None → wie 0 behandelt
    pc = a.compute_power_curve(watts)
    assert pc["5s"] == int((0 + 100 + 0 + 100 + 100) / 5)


# --------------------------------------------------------------------------
# detect_efforts
# --------------------------------------------------------------------------
def test_detect_efforts_single_sustained():
    watts = [100] * 30 + [0] * 30   # 30s über Schwelle
    efforts = a.detect_efforts(watts, None, ftp=100)  # threshold = 88
    assert len(efforts) == 1
    assert efforts[0]["duration_sec"] == 30
    assert efforts[0]["avg_power"] == 100
    assert efforts[0]["max_power"] == 100


def test_detect_efforts_too_short_ignored():
    watts = [100] * 10 + [0] * 10  # nur 10s < EFFORT_MIN_DURATION_SEC (20)
    assert a.detect_efforts(watts, None, ftp=100) == []


def test_detect_efforts_bridges_short_gap():
    # 25s über, 3s Einbruch (<=5 Toleranz), 25s über → ein zusammenhängender Effort
    watts = [100] * 25 + [0] * 3 + [100] * 25 + [0] * 10
    efforts = a.detect_efforts(watts, None, ftp=100)
    assert len(efforts) == 1
    assert efforts[0]["duration_sec"] == 53


def test_detect_efforts_splits_on_long_gap():
    # 25s über, 8s Einbruch (>5 Toleranz), 25s über → zwei Efforts
    watts = [100] * 25 + [0] * 8 + [100] * 25 + [0] * 5
    efforts = a.detect_efforts(watts, None, ftp=100)
    assert len(efforts) == 2


def test_detect_efforts_cap_and_chronological():
    # 35 Efforts (je 20s über, 10s Gap) → auf EFFORT_MAX_COUNT (30) gekappt, chronologisch
    block = [100] * 20 + [0] * 10
    watts = block * 35
    efforts = a.detect_efforts(watts, None, ftp=100)
    assert len(efforts) == a.EFFORT_MAX_COUNT
    offsets = [e["start_offset_sec"] for e in efforts]
    assert offsets == sorted(offsets)


def test_detect_efforts_avg_hr():
    watts = [100] * 30
    hr = [150] * 30
    efforts = a.detect_efforts(watts, hr, ftp=100)
    assert efforts[0]["avg_hr"] == 150


# --------------------------------------------------------------------------
# downsample_series
# --------------------------------------------------------------------------
def test_downsample_series_buckets():
    watts = [100] * 60  # 2 Buckets à 30s
    series = a.downsample_series(watts, None)
    assert len(series) == 2
    assert series[0] == {"t_min": 0.0, "avg_w": 100}
    assert series[1]["t_min"] == 0.5


def test_downsample_series_respects_max_points():
    watts = [100] * (30 * (a.TIMESERIES_MAX_POINTS + 100))
    series = a.downsample_series(watts, None)
    assert len(series) <= a.TIMESERIES_MAX_POINTS


def test_downsample_series_includes_hr():
    watts = [100] * 30
    hr = [140] * 30
    series = a.downsample_series(watts, hr)
    assert series[0]["avg_hr"] == 140


# --------------------------------------------------------------------------
# power_histogram
# --------------------------------------------------------------------------
def test_power_histogram_banding_and_sorting():
    watts = [0, 24, 25, 49, 50]
    hist = a.power_histogram(watts)
    assert hist == {"0-25": 2, "25-50": 2, "50-75": 1}
    # Schlüssel aufsteigend nach unterer Bandgrenze
    assert list(hist.keys()) == ["0-25", "25-50", "50-75"]


# --------------------------------------------------------------------------
# extract_wellness
# --------------------------------------------------------------------------
def test_extract_wellness_core_fields():
    rec = {"sleepSecs": 28800, "restingHR": 45, "hrv": 65.0, "ctl": 50.0, "atl": 40.0}
    out = a.extract_wellness(rec)
    assert out["sleep_hours"] == 8.0
    assert out["resting_hr"] == 45
    assert out["hrv"] == 65.0
    assert out["ctl_fitness"] == 50.0
    assert out["atl_fatigue"] == 40.0
    assert out["form_tsb"] == 10.0


def test_extract_wellness_skips_empty():
    out = a.extract_wellness({"hrv": "", "restingHR": None, "stress": 30})
    assert "hrv" not in out
    assert "resting_hr" not in out
    assert out["stress"] == 30.0


# --------------------------------------------------------------------------
# extract_metrics
# --------------------------------------------------------------------------
def _basic():
    return {"id": 1, "start_date_local": "2026-06-01T10:00:00", "name": "Test", "type": "Ride",
            "icu_average_watts": 200}


def test_extract_metrics_intensity_normalization():
    out = a.extract_metrics(_basic(), {"icu_intensity": 85}, [])
    assert out["session_metrics"]["intensity_factor"] == 0.85
    assert out["has_power_data"] is True


def test_extract_metrics_intensity_already_fraction():
    out = a.extract_metrics(_basic(), {"icu_intensity": 0.8}, [])
    assert out["session_metrics"]["intensity_factor"] == 0.8


def test_extract_metrics_zone_times_and_intervals():
    details = {"icu_zone_times": [{"id": "Z1", "secs": 100}, {"id": "Z2", "secs": 200}]}
    raw = [
        {"type": "WORK", "moving_time": 300, "average_watts": 250},
        {"moving_time": 0},          # ungültig → übersprungen
        "not-a-dict",                # ungültig → übersprungen
    ]
    out = a.extract_metrics(_basic(), details, raw)
    assert out["session_metrics"]["power_zones_sec"] == {"Z1": 100, "Z2": 200}
    assert len(out["intervals"]) == 1
    assert out["intervals"][0]["is_work_interval"] is True
    assert out["intervals"][0]["avg_power"] == 250


def test_extract_metrics_optional_sections():
    out = a.extract_metrics(_basic(), {}, [],
                            wellness_for_date={"hrv": 60},
                            deep_analysis={"power_curve": {"5s": 500}},
                            context_factors={"tags": ["heat"], "note": "x"})
    assert out["recovery_context"] == {"hrv": 60}
    assert out["deep_analysis"] == {"power_curve": {"5s": 500}}
    assert out["context_factors"]["tags"] == ["heat"]


def test_extract_metrics_no_power():
    out = a.extract_metrics({"id": 2, "type": "Ride"}, {}, [])
    assert out["has_power_data"] is False


# --------------------------------------------------------------------------
# build_final_json
# --------------------------------------------------------------------------
def test_build_final_json_sorts_and_attaches_wellness():
    acts = [{"date": "2026-06-01", "name": "a"}, {"date": "2026-06-03", "name": "c"},
            {"date": "2026-06-02", "name": "b"}]
    profile = {"ftp": 285}
    wellness = {"2026-06-02": {"hrv": 50}, "2026-06-01": {"hrv": 55}}
    out = a.build_final_json(acts, profile, wellness)
    assert out["user_profile"] == profile
    # absteigend nach Datum
    assert [x["name"] for x in out["activities"]] == ["c", "b", "a"]
    # Wellness aufsteigend mit Datum gemerged
    assert out["wellness_daily"] == [
        {"date": "2026-06-01", "hrv": 55},
        {"date": "2026-06-02", "hrv": 50},
    ]


def test_build_final_json_without_wellness():
    out = a.build_final_json([{"date": "2026-06-01"}], {"ftp": 250})
    assert "wellness_daily" not in out


# ==========================================================================
# Phase R — Lauf-Support
# ==========================================================================
def test_sport_of():
    assert a.sport_of("Run") == "running"
    assert a.sport_of("TrailRun") == "running"
    assert a.sport_of("Ride") == "cycling"
    assert a.sport_of("VirtualRide") == "cycling"
    assert a.sport_of(None) == "cycling"


def test_speed_to_pace():
    # 1000 m / 250 s = 4 m/s
    assert a.speed_to_pace(4.0) == 250
    assert a.speed_to_pace(0) is None
    assert a.speed_to_pace(None) is None


def test_is_unstructured_outdoor_includes_runs():
    assert a.is_unstructured_outdoor({"type": "Run"}, []) is True
    assert a.is_unstructured_outdoor({"type": "TrailRun"}, [{"type": "WORK"}, {"type": "WORK"}]) is True


def test_detect_pace_efforts():
    # threshold_speed 4 m/s, fraction 0.9 → ab 3.6 m/s zählt es. 30s @ 4.5 m/s = ein Effort.
    speed = [4.5] * 30 + [2.0] * 30
    efforts = a.detect_pace_efforts(speed, None, threshold_speed=4.0)
    assert len(efforts) == 1
    assert efforts[0]["duration_sec"] == 30
    assert efforts[0]["avg_pace_sec_per_km"] == a.speed_to_pace(4.5)


def test_detect_pace_efforts_needs_threshold():
    assert a.detect_pace_efforts([5.0] * 30, None, threshold_speed=None) == []


def test_compute_pace_curve():
    speed = [4.0] * 10  # konstant 4 m/s
    pc = a.compute_pace_curve(speed)
    assert pc["5s"] == 250  # 1000/4


def test_pace_histogram():
    # 4.0 m/s → 250 s/km → Band 240-255 (Bandbreite 15); 5.0 m/s → 200 → 195-210
    speed = [4.0, 4.0, 5.0]
    hist = a.pace_histogram(speed)
    assert sum(hist.values()) == 3
    assert list(hist.keys()) == sorted(hist.keys(), key=lambda k: int(k.split("-")[0]))


def test_extract_metrics_running_fields():
    basic = {"id": 9, "start_date_local": "2026-06-26T07:00:00", "name": "Lauf", "type": "Run",
             "icu_average_watts": 331, "average_speed": 3.389, "gap": 3.4,
             "average_cadence": 87.3, "average_stride": 1.16}
    out = a.extract_metrics(basic, {}, [])
    assert out["sport"] == "running"
    sm = out["session_metrics"]
    assert sm["avg_pace_sec_per_km"] == a.speed_to_pace(3.389)
    assert sm["gap_pace_sec_per_km"] == a.speed_to_pace(3.4)
    assert sm["avg_cadence_spm"] == 175  # 87.3*2 gerundet
    assert sm["avg_stride_m"] == 1.16


def test_extract_metrics_cycling_has_no_run_fields():
    out = a.extract_metrics({"id": 1, "type": "Ride", "icu_average_watts": 200}, {}, [])
    assert out["sport"] == "cycling"
    assert "avg_pace_sec_per_km" not in out["session_metrics"]


def test_extract_metrics_running_interval_pace():
    basic = {"id": 9, "type": "Run"}
    raw = [{"type": "WORK", "moving_time": 180, "average_speed": 3.5, "gap": 3.6}]
    out = a.extract_metrics(basic, {}, raw)
    iv = out["intervals"][0]
    assert iv["avg_pace_sec_per_km"] == a.speed_to_pace(3.5)
    assert iv["gap_pace_sec_per_km"] == a.speed_to_pace(3.6)


# ==========================================================================
# Optimierungs- & Bereinigungs-Tests (Historien-Export & Quick-Export)
# ==========================================================================
def test_prune_empty_and_nulls():
    input_data = {
        "keep_zero": 0,
        "keep_float_zero": 0.0,
        "keep_false": False,
        "keep_str": "valid",
        "drop_none": None,
        "drop_empty_str": "",
        "nested": {
            "val": 123,
            "drop_none": None,
            "empty_dict": {},
            "empty_list": []
        },
        "list_data": [
            {"keep": 1, "drop": None},
            None,
            "",
            {}
        ]
    }
    cleaned = a.prune_empty_and_nulls(input_data)
    assert cleaned == {
        "keep_zero": 0,
        "keep_float_zero": 0.0,
        "keep_false": False,
        "keep_str": "valid",
        "nested": {
            "val": 123
        },
        "list_data": [
            {"keep": 1}
        ]
    }


def test_filter_work_intervals():
    intervals = [
        {"interval_number": 1, "is_work_interval": False, "duration_sec": 600, "avg_power": 120},
        {"interval_number": 2, "is_work_interval": True, "duration_sec": 300, "avg_power": 300},
        {"interval_number": 3, "is_work_interval": False, "duration_sec": 120, "avg_power": 100},
        {"interval_number": 4, "is_work_interval": True, "duration_sec": 300, "avg_power": 310},
    ]
    filtered = a.filter_work_intervals(intervals)
    assert len(filtered) == 2
    assert filtered[0]["interval_number"] == 2
    assert filtered[1]["interval_number"] == 4


def test_filter_work_intervals_fallback_when_no_work_marked():
    intervals = [
        {"interval_number": 1, "duration_sec": 300, "avg_power": 150},
        {"interval_number": 2, "duration_sec": 600, "avg_power": 250},
    ]
    # Bei <= 5 Laps alle behalten
    assert len(a.filter_work_intervals(intervals)) == 2


def test_optimize_activity_for_history_recent():
    activity = {
        "id": "100",
        "date": "2026-08-15T10:00:00",
        "name": "Recent Ride",
        "session_metrics": {"norm_power": 250, "tss": 60},
        "intervals": [
            {"interval_number": 1, "is_work_interval": False, "avg_power": 100, "duration_sec": 300},
            {"interval_number": 2, "is_work_interval": True, "avg_power": 300, "duration_sec": 600},
        ],
        "recovery_context": {"hrv": 65},
        "deep_analysis": {
            "power_curve": {"5s": 600, "20min": 260},
            "power_timeseries": [{"t_min": 1, "avg_w": 200}],
            "power_distribution": {"200-225": 100}
        }
    }
    opt = a.optimize_activity_for_history(activity, is_recent=True)
    # recovery_context und power_timeseries müssen entfernt sein
    assert "recovery_context" not in opt
    assert "power_timeseries" not in opt["deep_analysis"]
    # power_curve, power_distribution und gefilterte Intervalle müssen bleiben
    assert opt["deep_analysis"]["power_curve"] == {"5s": 600, "20min": 260}
    assert opt["deep_analysis"]["power_distribution"] == {"200-225": 100}
    assert len(opt["intervals"]) == 1
    assert opt["intervals"][0]["interval_number"] == 2


def test_optimize_activity_for_history_old():
    activity = {
        "id": "50",
        "date": "2026-03-01T10:00:00",
        "name": "Old Ride",
        "session_metrics": {"norm_power": 220, "tss": 50},
        "intervals": [
            {"interval_number": 1, "is_work_interval": True, "avg_power": 280, "duration_sec": 300}
        ],
        "recovery_context": {"hrv": 60},
        "deep_analysis": {
            "power_curve": {"5s": 550},
            "power_timeseries": [{"t_min": 1, "avg_w": 180}],
            "power_distribution": {"150-175": 200}
        }
    }
    opt = a.optimize_activity_for_history(activity, is_recent=False)
    # Für alte Einheiten: Keine Intervalle, keine Timeseries, keine Histogramme
    assert "intervals" not in opt
    assert "recovery_context" not in opt
    assert "power_timeseries" not in opt["deep_analysis"]
    assert "power_distribution" not in opt["deep_analysis"]
    # Aber Session Metrics und Power Curve bleiben erhalten
    assert opt["session_metrics"]["norm_power"] == 220
    assert opt["deep_analysis"]["power_curve"] == {"5s": 550}


def test_build_final_json_quick_vs_history_modes():
    act_recent = {
        "id": "1", "date": "2026-08-15T10:00:00",
        "intervals": [{"interval_number": 1, "is_work_interval": False, "duration_sec": 60, "avg_power": 100}],
        "recovery_context": {"hrv": 65},
        "deep_analysis": {
            "power_timeseries": [{"t_min": 0, "avg_w": 100}],
            "power_curve": {"5s": 500}
        }
    }
    act_old = {
        "id": "2", "date": "2026-01-01T10:00:00",
        "intervals": [{"interval_number": 1, "is_work_interval": True, "duration_sec": 300, "avg_power": 250}],
        "recovery_context": {"hrv": 60},
        "deep_analysis": {
            "power_timeseries": [{"t_min": 0, "avg_w": 100}],
            "power_curve": {"5s": 450}
        }
    }
    profile = {"ftp": 250}
    wellness = {"2026-08-15": {"hrv": 65}, "2026-01-01": {"hrv": 60}}

    # Quick Mode: behält alle Details
    res_quick = a.build_final_json([act_recent], profile, wellness, mode="quick")
    act_q = res_quick["activities"][0]
    assert "recovery_context" in act_q
    assert "power_timeseries" in act_q["deep_analysis"]
    assert len(act_q["intervals"]) == 1

    # History Mode: wendet Tiered Optimization an
    res_hist = a.build_final_json([act_recent, act_old], profile, wellness, mode="history", recent_days=30)
    assert len(res_hist["activities"]) == 2
    # act_recent ist jüngste Einheit: keine Timeseries, keine recovery_context, aber Intervals
    a_rec = [x for x in res_hist["activities"] if x["id"] == "1"][0]
    assert "recovery_context" not in a_rec
    assert "power_timeseries" not in a_rec["deep_analysis"]

    # act_old ist älter als 30 Tage: keine intervals
    a_old = [x for x in res_hist["activities"] if x["id"] == "2"][0]
    assert "intervals" not in a_old
    assert "power_timeseries" not in a_old["deep_analysis"]
    assert a_old["deep_analysis"]["power_curve"] == {"5s": 450}


def test_format_duration():
    assert a.format_duration(0) == "0min"
    assert a.format_duration(45) == "0min"
    assert a.format_duration(120) == "2min"
    assert a.format_duration(3600) == "1:00h"
    assert a.format_duration(4500) == "1:15h"


def test_build_history_markdown():
    profile = {
        "cycling": {"ftp": 260, "weight_kg": 74.5, "max_hr": 188, "vo2max": 52},
        "running": {"threshold_pace_sec_per_km": 270, "run_ftp": 285, "lthr": 170}
    }
    activities = [
        {
            "id": "1",
            "date": "2026-08-15T10:00:00",
            "name": "Schwellentraining 4x8",
            "sport": "cycling",
            "session_metrics": {
                "duration_sec": 4800,
                "distance_m": 42000.0,
                "norm_power": 275,
                "avg_power": 250,
                "avg_hr": 158,
                "training_stress_score": 95,
                "intensity_factor": 0.92,
                "aerobic_decoupling": 1.8
            }
        },
        {
            "id": "2",
            "date": "2026-08-14T07:00:00",
            "name": "Morgenlauf Z2",
            "sport": "running",
            "session_metrics": {
                "duration_sec": 3000,
                "distance_m": 10000.0,
                "avg_pace_sec_per_km": 300,
                "avg_hr": 140,
                "training_stress_score": 45,
                "intensity_factor": 0.80,
                "aerobic_decoupling": -0.5
            }
        }
    ]
    wellness = {
        "2026-08-15": {
            "sleep_hours": 7.8, "hrv": 68.0, "resting_hr": 46, "ctl_fitness": 62.4,
            "atl_fatigue": 55.1, "form_tsb": 7.3, "stress": 22.0
        }
    }

    md = a.build_history_markdown(activities, profile, wellness)
    # Check headers and content
    assert "# 🚴 Intervals.icu Trainings- & Erholungs-Historie" in md
    assert "FTP: 260 W" in md
    assert "Schwellen-Pace: 4:30/km" in md
    assert "Schwellentraining 4x8" in md
    assert "1:20h" in md
    assert "42.0 km" in md
    assert "275 W" in md
    assert "Morgenlauf Z2" in md
    assert "5:00/km" in md
    # Erholungsdaten erscheinen als Monatsmittel mit Spannweite statt als Tageszeile.
    assert "68 (68–68)" in md
    assert "+7.3" in md or "7.3" in md


def test_extract_metrics_filters_microlaps_and_retains_torque():
    basic = {"id": 10, "type": "Ride"}
    raw_intervals = [
        {"type": "WORK", "moving_time": 2, "average_watts": 200},  # < 5s → Ignoriert
        {"type": "WORK", "moving_time": 4, "average_watts": 200},  # < 5s → Ignoriert
        {"type": "WORK", "moving_time": 60, "average_watts": 250, "average_torque": 22.5, "average_cadence": 90}
    ]
    out = a.extract_metrics(basic, {}, raw_intervals)
    assert len(out["intervals"]) == 1
    assert out["intervals"][0]["duration_sec"] == 60
    assert out["intervals"][0]["avg_torque"] == 22.5
    assert out["intervals"][0]["avg_cadence"] == 90


def test_build_final_json_sport_profile_trimming():
    profile = {
        "cycling": {"ftp": 250},
        "running": {"threshold_pace_sec_per_km": 300}
    }
    bike_only = [{"date": "2026-08-01", "sport": "cycling"}]
    run_only = [{"date": "2026-08-01", "sport": "running"}]
    mixed = [{"date": "2026-08-01", "sport": "cycling"}, {"date": "2026-08-02", "sport": "running"}]

    # In Quick-Export: nur cycling → running wird getrimmt
    res_bike = a.build_final_json(bike_only, profile, mode="quick")
    assert "cycling" in res_bike["user_profile"]
    assert "running" not in res_bike["user_profile"]

    # In Quick-Export: nur running → cycling wird getrimmt
    res_run = a.build_final_json(run_only, profile, mode="quick")
    assert "running" in res_run["user_profile"]
    assert "cycling" not in res_run["user_profile"]

    # Bei gemischten Aktivitäten: beide bleiben
    res_mixed = a.build_final_json(mixed, profile, mode="quick")
    assert "cycling" in res_mixed["user_profile"]
    assert "running" in res_mixed["user_profile"]


# ==========================================================================
# Phase Q — Verlustfreier Quick-Export & Outdoor-Tiefenanalyse
# ==========================================================================
def test_format_time_offset():
    assert a.format_time_offset(0) == "00:00"
    assert a.format_time_offset(45) == "00:45"
    assert a.format_time_offset(750) == "12:30"
    assert a.format_time_offset(3665) == "1:01:05"


def test_compute_coasting_stats():
    # 60s Tretzeit (200W) + 20s Freilauf (0W) = 80s
    watts = [200] * 60 + [0] * 20
    stats = a.compute_coasting_stats(watts)
    assert stats["total_moving_sec"] == 80
    assert stats["pedaling_sec"] == 60
    assert stats["coasting_sec"] == 20
    assert stats["pedaling_pct"] == 75.0
    assert stats["coasting_pct"] == 25.0


def test_compute_coasting_stats_empty():
    assert a.compute_coasting_stats([]) is None


def test_calculate_normalized_power():
    # Konstante Leistung = NP entspricht Avg Power
    watts = [200] * 120
    np_val = a.calculate_normalized_power(watts)
    assert np_val == 200

    # Stochastische Leistung: NP ist höher als der arithmetische Durchschnitt
    watts_var = [100] * 30 + [300] * 30 + [100] * 30 + [300] * 30
    avg_w = sum(watts_var) / len(watts_var)
    np_var = a.calculate_normalized_power(watts_var)
    assert avg_w == 200
    assert np_var > avg_w


def test_compute_pacing_segments():
    # 4 Phasen à 120s = 480s (8 min)
    # Phase 1: 200W @ 130 bpm
    # Phase 2: 200W @ 135 bpm
    # Phase 3: 200W @ 140 bpm
    # Phase 4: 200W @ 145 bpm (Cardiac Drift)
    watts = [200] * 480
    hr = [130] * 120 + [135] * 120 + [140] * 120 + [145] * 120
    cadence = [90] * 480
    
    segs = a.compute_pacing_segments(watts, hr, cadence, n_segments=4)
    assert len(segs) == 4
    assert segs[0]["phase"] == "Phase 1 (0-25%)"
    assert segs[0]["avg_power"] == 200
    assert segs[0]["avg_hr"] == 130
    assert segs[0]["avg_cadence"] == 90
    assert segs[0]["decoupling_pct"] is None  # Basis
    
    # In Phase 4 ist HF höher bei gleicher Leistung -> Entkopplung > 0
    assert segs[3]["avg_hr"] == 145
    assert segs[3]["decoupling_pct"] > 0


def test_detect_efforts_with_cadence_and_intensity():
    watts = [300] * 60 + [100] * 60
    hr = [160] * 60 + [120] * 60
    cadence = [95] * 60 + [80] * 60
    
    efforts = a.detect_efforts(watts, hr, ftp=250, cadence=cadence)
    assert len(efforts) == 1
    eff = efforts[0]
    assert eff["avg_power"] == 300
    assert eff["max_power"] == 300
    assert eff["intensity_pct"] == 120.0  # 300 / 250
    assert eff["avg_hr"] == 160
    assert eff["max_hr"] == 160
    assert eff["avg_cadence"] == 95


def test_extract_metrics_own_rpe_wins_over_imported():
    """`icu_rpe` (eigene Eingabe in Intervals.icu oder ErgCockpit) hat Vorrang vor `perceived_exertion`."""
    basic = {"id": "124", "start_date_local": "2026-12-16T19:19:00", "name": "Z1", "type": "VirtualRide"}
    base = {"moving_time": 1800, "elapsed_time": 1800, "icu_average_watts": 136}
    sm = a.extract_metrics(basic, {**base, "icu_rpe": 3, "perceived_exertion": 6.0}, [])["session_metrics"]
    assert sm["perceived_exertion"] == 3.0
    sm = a.extract_metrics(basic, {**base, "icu_rpe": None, "perceived_exertion": 6.0}, [])["session_metrics"]
    assert sm["perceived_exertion"] == 6.0
    sm = a.extract_metrics(basic, {**base, "icu_rpe": 8}, [])["session_metrics"]
    assert sm["perceived_exertion"] == 8.0
    sm = a.extract_metrics(basic, base, [])["session_metrics"]
    assert sm["perceived_exertion"] is None


def test_work_cadence_hr_in_overview_columns():
    """Arbeit, Ø TF/Drehmoment und Ø/Max HF stehen auch in den Übersichtszeilen (nicht nur im Einheitenblock)."""
    assert a.work_kj(243996) == 244
    assert a.work_kj(500) == 1
    assert a.work_kj(None) is None and a.work_kj(0) is None
    basic = {"id": "125", "start_date_local": "2026-12-16T19:19:00", "name": "Z1", "type": "VirtualRide"}
    details = {"moving_time": 1799, "icu_average_watts": 136, "average_cadence": 91.74, "average_heartrate": 101,
               "max_heartrate": 107, "icu_joules": 243996, "carbs_used": 62, "calories": 265, "trainer": True}
    sm = a.extract_metrics(basic, details, [])["session_metrics"]
    assert sm["work_kj"] == 244
    assert a._fmt_hr_pair(sm) == "101 / 107"
    assert a._fmt_cadence_torque(sm, "cycling") == "91 rpm / 14.3 Nm"
    assert a._fmt_work_carbs(sm) == "244 kJ / 62 g KH"
    # älterer Cache-Eintrag ohne work_kj: Näherung aus Ø Leistung × Zeit, gekennzeichnet
    old = {k: v for k, v in sm.items() if k != "work_kj"}
    assert a._fmt_work_carbs(old) == "≈245 kJ / 62 g KH"
    assert a._fmt_work_carbs({}) == "-"
    assert a._fmt_hr_pair({}) == "-"
    assert a._fmt_cadence_torque({"avg_cadence_spm": 172}, "running") == "172 spm"


def test_extract_metrics_enriched_fields():
    basic = {"id": "123", "start_date_local": "2026-08-20T10:00:00", "name": "Bergfahrt", "type": "Ride"}
    details = {
        "moving_time": 3600,
        "elapsed_time": 3900,
        "distance": 32000.0,
        "total_elevation_gain": 850.0,
        "total_elevation_loss": 850.0,
        "icu_average_watts": 220,
        "icu_weighted_avg_watts": 245,
        "icu_pm_p_max": 650,
        "average_heartrate": 145,
        "max_heartrate": 178,
        "average_cadence": 84,
        "average_torque": 25.4,
        "icu_training_load": 75,
        "icu_intensity": 82.0,
        "icu_variability_index": 1.11,
        "icu_efficiency_factor": 1.69,
        "decoupling": 2.1,
        "calories": 780,
        "carbs_used": 110,
        "icu_hr_zone_times": [{"id": "Z1", "secs": 300}, {"id": "Z2", "secs": 1800}, {"id": "Z3", "secs": 1500}],
        "feel": 4,
        "perceived_exertion": 7.0,
        "trainer": False,
        "description": "Schöne Tour im Schwarzwald"
    }
    raw_intervals = [
        {
            "type": "WORK",
            "start_time": 600,
            "moving_time": 1200,
            "average_watts": 280,
            "weighted_average_watts": 285,
            "average_heartrate": 165,
            "max_heartrate": 175,
            "min_heartrate": 140,
            "average_cadence": 88,
            "total_elevation_gain": 400.0,
            "intensity": 105.0,
            "wbal_min": 12000
        }
    ]
    
    out = a.extract_metrics(basic, details, raw_intervals)
    assert out["description"] == "Schöne Tour im Schwarzwald"
    sm = out["session_metrics"]
    assert sm["elevation_loss_m"] == 850.0
    assert sm["feel"] == 4
    assert sm["perceived_exertion"] == 7.0
    assert sm["trainer"] is False
    assert sm["hr_zones_sec"] == {"Z1": 300, "Z2": 1800, "Z3": 1500}
    
    iv = out["intervals"][0]
    assert iv["start_offset_sec"] == 600
    assert iv["max_hr"] == 175
    assert iv["min_hr"] == 140
    assert iv["elevation_gain_m"] == 400.0
    assert iv["intensity_pct"] == 105.0
    assert iv["wbal_min"] == 12000


def test_build_quick_markdown():
    profile = {
        "cycling": {"ftp": 260, "weight_kg": 75.0, "max_hr": 190, "age": 32, "vo2max": 54, "lthr": 172},
        "running": {"threshold_pace_sec_per_km": 280, "run_ftp": 290}
    }
    activities = [
        {
            "id": "1001",
            "date": "2026-08-20T14:30:00",
            "name": "Outdoor Intervallfahrt",
            "sport": "cycling",
            "type": "Ride",
            "description": "4x8 Min K3 am Berg",
            "session_metrics": {
                "duration_sec": 5400,
                "distance_m": 48000.0,
                "elevation_gain_m": 600.0,
                "elevation_loss_m": 600.0,
                "avg_power": 210,
                "norm_power": 245,
                "avg_hr": 142,
                "max_hr": 178,
                "avg_cadence": 85,
                "avg_torque": 23.5,
                "training_stress_score": 115,
                "intensity_factor": 0.88,
                "variability_index": 1.16,
                "efficiency_factor": 1.72,
                "aerobic_decoupling": 2.5,
                "calories": 1100,
                "carbs_used_g": 160,
                "heart_rate_recovery": 36,
                "joules_above_ftp": 15000,
                "max_wbal_depletion": 8000,
                "feel": 4,
                "perceived_exertion": 7.5,
                "trainer": False,
                "power_zones_sec": {"Z1": 600, "Z2": 2400, "Z4": 1920, "Z5": 480},
                "hr_zones_sec": {"Z1": 500, "Z2": 2500, "Z4": 2000, "Z5": 400}
            },
            "intervals": [
                {
                    "interval_number": 1, "start_offset_sec": 900, "label": "WORK 1", "duration_sec": 480,
                    "avg_power": 280, "norm_power": 282, "intensity_pct": 107.7, "avg_hr": 165, "max_hr": 173,
                    "avg_cadence": 82, "decoupling": 1.0, "is_work_interval": True
                }
            ],
            "deep_analysis": {
                "coasting_stats": {"pedaling_sec": 4400, "coasting_sec": 1000, "pedaling_pct": 81.5, "coasting_pct": 18.5},
                "power_curve": {"5s": 650, "1m": 420, "5m": 310, "20m": 265, "60m": 230},
                "pacing_segments": [
                    {"phase": "Phase 1 (0-25%)", "start_offset_sec": 0, "duration_sec": 1350, "avg_power": 220, "norm_power": 240, "avg_hr": 138, "avg_cadence": 88, "efficiency_factor": 1.74, "decoupling_pct": None},
                    {"phase": "Phase 4 (75-100%)", "start_offset_sec": 4050, "duration_sec": 1350, "avg_power": 200, "norm_power": 230, "avg_hr": 146, "avg_cadence": 82, "efficiency_factor": 1.58, "decoupling_pct": 9.2}
                ],
                "detected_efforts": [
                    {"start_offset_sec": 900, "duration_sec": 480, "avg_power": 280, "max_power": 310, "intensity_pct": 107.7, "avg_hr": 165, "max_hr": 173, "avg_cadence": 82}
                ],
                "power_distribution": {"150-175": 600, "200-225": 1800, "275-300": 1920}
            },
            "context_factors": {"tags": ["heat"], "note": "Sehr heiß (30 Grad)"}
        }
    ]
    wellness = {
        "2026-08-20": {
            "sleep_hours": 7.5, "hrv": 64.0, "resting_hr": 47, "spO2": 98.0, "stress": 25.0,
            "ctl_fitness": 65.0, "atl_fatigue": 58.0, "form_tsb": 7.0, "comments": "Gut erholt"
        }
    }
    
    md = a.build_quick_markdown(activities, profile, wellness)
    
    assert "# ⚡ Intervals.icu Quick-Export" in md
    assert "FTP: 260 W (3.47 W/kg)" in md
    assert "Outdoor Intervallfahrt" in md
    assert "4x8 Min K3 am Berg" in md
    assert "Gefühl: 4/5" in md
    assert "Belastung: 7.5/10" in md
    assert "heat" in md
    assert "Tretzeit vs. Freilauf" in md
    assert "81.5%" in md
    assert "Leistungs-Zonen" in md
    assert "Herzfrequenz-Zonen" in md
    assert "Pacing- & Ermüdungsverlauf" in md
    assert "Phase 1 (0-25%)" in md
    assert "Detaillierte Intervall- & Lap-Tabelle" in md
    assert "WORK 1" in md
    assert "Mean Maximal Power" in md
    assert "650 W" in md
    assert "8.67" in md  # 650 / 75
    assert "Automatisch identifizierte Belastungsspitzen" in md


def test_build_quick_markdown_5_mixed_units():
    profile = {
        "cycling": {"ftp": 250, "weight_kg": 72.0, "max_hr": 185},
        "running": {"threshold_pace_sec_per_km": 270, "run_ftp": 280, "lthr": 168}
    }
    activities = [
        {
            "id": "1", "date": "2026-08-21T06:30:00", "name": "Nüchternlauf Z2", "sport": "running", "type": "Run",
            "session_metrics": {"duration_sec": 3600, "distance_m": 12000.0, "avg_pace_sec_per_km": 300, "gap_pace_sec_per_km": 295, "avg_hr": 138, "avg_cadence_spm": 172, "avg_stride_m": 1.15, "pace_zones_sec": {"Z1": 600, "Z2": 3000}},
            "deep_analysis": {"pace_curve": {"5s": 220, "1m": 240, "5m": 260}, "detected_efforts": [{"start_offset_sec": 1200, "duration_sec": 60, "avg_pace_sec_per_km": 240, "best_pace_sec_per_km": 230, "intensity_pct": 112.5, "avg_hr": 155}]}
        },
        {
            "id": "2", "date": "2026-08-20T17:00:00", "name": "Freie Feierabendrunde", "sport": "cycling", "type": "Ride",
            "session_metrics": {"duration_sec": 7200, "distance_m": 60000.0, "avg_power": 190, "norm_power": 220, "avg_hr": 135, "max_hr": 168, "power_zones_sec": {"Z1": 1200, "Z2": 4500, "Z3": 1500}},
            "deep_analysis": {
                "coasting_stats": {"total_moving_sec": 7200, "pedaling_sec": 5900, "coasting_sec": 1300, "pedaling_pct": 81.9, "coasting_pct": 18.1},
                "pacing_segments": [
                    {"phase": "Phase 1 (0-25%)", "start_offset_sec": 0, "duration_sec": 1800, "avg_power": 195, "norm_power": 222, "avg_hr": 132, "efficiency_factor": 1.68, "decoupling_pct": None},
                    {"phase": "Phase 2 (25-50%)", "start_offset_sec": 1800, "duration_sec": 1800, "avg_power": 192, "norm_power": 220, "avg_hr": 134, "efficiency_factor": 1.64, "decoupling_pct": 2.4},
                    {"phase": "Phase 3 (50-75%)", "start_offset_sec": 3600, "duration_sec": 1800, "avg_power": 188, "norm_power": 218, "avg_hr": 136, "efficiency_factor": 1.60, "decoupling_pct": 4.8},
                    {"phase": "Phase 4 (75-100%)", "start_offset_sec": 5400, "duration_sec": 1800, "avg_power": 185, "norm_power": 215, "avg_hr": 139, "efficiency_factor": 1.55, "decoupling_pct": 7.7}
                ]
            }
        },
        {
            "id": "3", "date": "2026-08-19T18:00:00", "name": "Rolle VO2max Intervalle", "sport": "cycling", "type": "VirtualRide",
            "session_metrics": {"duration_sec": 4200, "avg_power": 230, "norm_power": 265, "trainer": True, "feel": 3, "perceived_exertion": 8.5},
            "intervals": [{"interval_number": 1, "label": "WORK", "duration_sec": 180, "avg_power": 310, "is_work_interval": True, "avg_hr": 174}]
        },
        {
            "id": "4", "date": "2026-08-18T07:00:00", "name": "Lockerer Morgenlauf", "sport": "running", "type": "Run",
            "session_metrics": {"duration_sec": 2400, "distance_m": 8000.0, "avg_pace_sec_per_km": 300}
        },
        {
            "id": "5", "date": "2026-08-17T16:00:00", "name": "Regenerationsfahrt", "sport": "cycling", "type": "Ride",
            "session_metrics": {"duration_sec": 2700, "avg_power": 130, "norm_power": 135, "avg_hr": 110}
        }
    ]
    md = a.build_quick_markdown(activities, profile)
    assert len(md) > 1000
    assert "Analysierte Einheiten: 5" in md
    assert "Nüchternlauf Z2" in md
    assert "Freie Feierabendrunde" in md
    assert "Rolle VO2max Intervalle" in md
    assert "Lockerer Morgenlauf" in md
    assert "Regenerationsfahrt" in md
    assert "Indoor / Smart Trainer" in md
    assert "Outdoor" in md
    assert "5:00/km" in md
    assert "Phase 4 (75-100%)" in md
    assert "+7.7%" in md
    assert "Vergleichende Übersicht der exportierten Einheiten" in md


def test_multi_activity_summary_only_for_multiple_units():
    profile = {"cycling": {"ftp": 250, "weight_kg": 75}}
    single = [{"id": "1", "date": "2026-08-20T10:00:00", "name": "Ride", "sport": "cycling", "session_metrics": {"avg_power": 200}}]
    md_single = a.build_quick_markdown(single, profile)
    assert "Vergleichende Übersicht der exportierten Einheiten" not in md_single

    double = single + [{"id": "2", "date": "2026-08-19T10:00:00", "name": "Run", "sport": "running", "session_metrics": {"avg_pace_sec_per_km": 300}}]
    md_double = a.build_quick_markdown(double, profile)
    assert "Vergleichende Übersicht der exportierten Einheiten" in md_double
    assert "Ride" in md_double
    assert "Run" in md_double


def test_build_quick_markdown_sleep_score_and_readiness():
    profile = {"cycling": {"ftp": 250, "weight_kg": 75}}
    act = [{"id": "1", "date": "2026-08-20T10:00:00", "name": "Ride", "sport": "cycling", "session_metrics": {}}]
    wellness = {
        "2026-08-20": {
            "sleep_hours": 7.5, "sleep_score": 85, "readiness": 78.0,
            "hrv": 65.0, "resting_hr": 48
        }
    }
    md = a.build_quick_markdown(act, profile, wellness)
    assert "7.5h (Score 85)" in md
    assert "Readiness: 78.0" in md



def test_parse_zone_times():
    # 1. Dict-Liste
    dict_list = [{"id": "Z1", "secs": 120}, {"id": "Z2", "secs": 450}]
    assert a.parse_zone_times(dict_list) == {"Z1": 120, "Z2": 450}

    # 2. Integer-Liste (wie bei icu_hr_zone_times von Intervals.icu)
    int_list = [100, 200, 300, 400, 500]
    assert a.parse_zone_times(int_list) == {"Z1": 100, "Z2": 200, "Z3": 300, "Z4": 400, "Z5": 500}

    # 3. None / leer / ungültig
    assert a.parse_zone_times(None) == {}
    assert a.parse_zone_times([]) == {}
    assert a.parse_zone_times("ungueltig") == {}


def test_extract_metrics_integer_hr_zone_times():
    basic = {"id": "i178049545", "start_date_local": "2026-08-20T17:00:00", "name": "Abendausfahrt", "type": "Ride"}
    # Simuliert Intervals.icu API Response mit icu_hr_zone_times als Liste von Integern
    details = {
        "moving_time": 3600,
        "icu_average_watts": 200,
        "icu_zone_times": [{"id": "Z1", "secs": 600}, {"id": "Z2", "secs": 3000}],
        "icu_hr_zone_times": [300, 1800, 1200, 300, 0]  # List of ints!
    }
    out = a.extract_metrics(basic, details, [])
    assert out["session_metrics"]["hr_zones_sec"] == {"Z1": 300, "Z2": 1800, "Z3": 1200, "Z4": 300, "Z5": 0}
    assert out["session_metrics"]["power_zones_sec"] == {"Z1": 600, "Z2": 3000}







# =========================================================================
# --- Trendauswertung über Zeitblöcke ---
# =========================================================================

def _act(date, sport="cycling", **metrics):
    """Kompakte Testaktivität."""
    deep = metrics.pop("deep_analysis", None)
    act = {"id": metrics.pop("id", date), "date": f"{date}T09:00:00",
           "name": metrics.pop("name", "Einheit"), "sport": sport,
           "session_metrics": metrics}
    if deep:
        act["deep_analysis"] = deep
    return act


def test_group_by_month_sorts_and_skips_invalid():
    acts = [_act("2026-08-05"), _act("2026-06-01"), {"date": ""}, "kein dict"]
    grouped = a.group_by_month(acts)
    assert list(grouped) == ["2026-06", "2026-08"]
    assert len(grouped["2026-08"]) == 1


def test_group_by_month_empty():
    assert a.group_by_month([]) == {}
    assert a.group_by_month(None) == {}


def test_power_curve_from_response():
    pc = {"secs": [5, 60, 300, 1200], "watts": [900, 500, 350, 300]}
    curve = a.power_curve_from_response(pc)
    assert curve["5s"] == 900
    assert curve["20min"] == 300
    # Nicht gelieferte Dauern fehlen, statt geraten zu werden.
    assert "60min" not in curve


def test_power_curve_from_response_tolerates_garbage():
    assert a.power_curve_from_response(None) == {}
    assert a.power_curve_from_response({}) == {}
    assert a.power_curve_from_response({"secs": "kaputt", "watts": []}) == {}


def test_mmp_progression_tracks_improvement():
    acts = [
        _act("2026-06-05", deep_analysis={"power_curve": {"20min": 300, "5min": 380}}),
        _act("2026-06-20", deep_analysis={"power_curve": {"20min": 310, "5min": 370}}),
        _act("2026-07-10", deep_analysis={"power_curve": {"20min": 325, "5min": 395}}),
    ]
    result = a.build_mmp_progression(acts, weight_kg=70.0)

    assert result["cycling"]["months"]["2026-06"]["values"]["20min"] == 310
    assert result["cycling"]["months"]["2026-06"]["sessions"] == 2
    assert result["cycling"]["months"]["2026-07"]["values"]["20min"] == 325
    assert result["cycling"]["season_best"]["20min"] == 325
    assert result["cycling"]["season_best"]["5min"] == 395


def test_mmp_progression_uses_lowest_pace_for_running():
    """Beim Laufen ist der kleinere Wert (schnellere Pace) der bessere."""
    acts = [
        _act("2026-06-05", sport="running", deep_analysis={"pace_curve": {"5min": 280}}),
        _act("2026-06-20", sport="running", deep_analysis={"pace_curve": {"5min": 265}}),
    ]
    result = a.build_mmp_progression(acts)
    assert result["running"]["months"]["2026-06"]["values"]["5min"] == 265
    assert result["running"]["season_best"]["5min"] == 265


def test_mmp_progression_without_curves():
    result = a.build_mmp_progression([_act("2026-06-05")])
    assert result["cycling"]["months"] == {}
    assert result["cycling"]["season_best"] == {}


def test_efficiency_trend_only_uses_comparable_sessions():
    """Harte Einheiten dürfen den Effizienztrend nicht verfälschen."""
    acts = [
        # Zählt: lang, moderat, mit HF und EF
        _act("2026-06-05", duration_sec=5400, intensity_factor=0.72,
             efficiency_factor=1.60, avg_hr=140, aerobic_decoupling=3.0,
             heart_rate_recovery=30),
        # Zu kurz
        _act("2026-06-06", duration_sec=1200, intensity_factor=0.70,
             efficiency_factor=9.99, avg_hr=140),
        # Zu intensiv
        _act("2026-06-07", duration_sec=5400, intensity_factor=0.98,
             efficiency_factor=9.99, avg_hr=170),
        # Ohne Herzfrequenz
        _act("2026-06-08", duration_sec=5400, intensity_factor=0.70, efficiency_factor=9.99),
    ]
    trend = a.build_efficiency_trend(acts)
    entry = trend["2026-06"]["cycling"]
    assert entry["sessions"] == 1
    assert entry["efficiency_factor"] == 1.60


def test_efficiency_trend_empty_when_nothing_comparable():
    assert a.build_efficiency_trend([_act("2026-06-05", duration_sec=600)]) == {}


def test_decoupling_is_robust_against_artifacts():
    """Ein Metrik-Artefakt darf den Monatswert nicht kippen.

    In echten Daten hatte eine Einheit mit IF 0.39 eine Entkopplung von -400.6 % —
    ein Zusammenbruch der Berechnung bei sehr niedriger Intensitaet. Der arithmetische
    Mittelwert zog den Juniwert dadurch von etwa +2 % auf -20.9 %.
    """
    base = dict(duration_sec=5400, intensity_factor=0.70, efficiency_factor=1.60, avg_hr=140)
    acts = [
        _act("2026-06-01", id="1", aerobic_decoupling=2.0, **base),
        _act("2026-06-02", id="2", aerobic_decoupling=3.0, **base),
        _act("2026-06-03", id="3", aerobic_decoupling=1.0, **base),
        _act("2026-06-04", id="4", name="Rollentraining", aerobic_decoupling=-400.6, **base),
    ]
    entry = a.build_efficiency_trend(acts)["2026-06"]["cycling"]

    assert entry["decoupling"] == 2.0                  # Median der verwertbaren Werte
    assert entry["sessions"] == 4                      # alle vier zaehlen fuer die Effizienz
    assert entry["decoupling_sessions"] == 3           # das Artefakt floss nicht ein
    # Das Verworfene wird benannt, nicht still entfernt.
    assert entry["decoupling_discarded"][0][1] == "2026-06-04"


def test_high_decoupling_from_group_ride_stays_visible():
    """Eine sportphysiologisch normale, hohe Entkopplung darf nicht verschwinden.

    Echter Fall: Gruppenausfahrt am 2026-08-20 mit 26.4 % — Fuehrungsarbeit am Anfang,
    danach ruhig im Feld bei sehr niedrigen Watt. Das beschreibt den Verlauf der Fahrt
    und ist kein Fehler. Der Median allein haette im Bericht nur 3.7 % gezeigt.
    """
    base = dict(duration_sec=5400, intensity_factor=0.60, efficiency_factor=1.70, avg_hr=130)
    acts = [_act(f"2026-08-{d:02d}", id=str(d), aerobic_decoupling=3.5, **base)
            for d in range(10, 19)]
    acts.append(_act("2026-08-20", id="gruppe", name="Abendausfahrt",
                     aerobic_decoupling=26.4, **base))

    entry = a.build_efficiency_trend(acts)["2026-08"]["cycling"]

    # Sie zaehlt normal mit, wird also nicht verworfen.
    assert entry["decoupling_sessions"] == 10
    assert entry["decoupling_max"] == 26.4
    # ... und wird als bemerkenswert benannt.
    assert any(d == "2026-08-20" for _, d, _ in entry["decoupling_notable"])

    md = a.build_history_markdown(acts, {"cycling": {"ftp": 295, "weight_kg": 74.5}})
    assert "26.4" in md or "+26" in md, "Hohe Entkopplung im Bericht nicht sichtbar"
    assert "2026-08-20" in md
    assert "auffälliger Entkopplung" in md


def test_decoupling_range_shown_in_report():
    """Die Spanne macht sichtbar, ob ein Monat gleichmaessig verlief."""
    base = dict(duration_sec=5400, intensity_factor=0.60, efficiency_factor=1.70, avg_hr=130)
    acts = [
        _act("2026-08-10", id="1", aerobic_decoupling=-11.2, **base),
        _act("2026-08-11", id="2", aerobic_decoupling=3.7, **base),
        _act("2026-08-12", id="3", aerobic_decoupling=10.5, **base),
    ]
    entry = a.build_efficiency_trend(acts)["2026-08"]["cycling"]
    assert entry["decoupling_min"] == -11.2
    assert entry["decoupling_max"] == 10.5

    md = a.build_history_markdown(acts, {"cycling": {"ftp": 295, "weight_kg": 74.5}})
    assert "-11 bis +11" in md or "-11 bis +10" in md


def test_reading_guide_does_not_frame_high_decoupling_as_bad():
    """Die Lesehilfe darf hohe Entkopplung nicht pauschal als Warnsignal darstellen."""
    md = a.build_history_markdown(
        [_act("2026-08-10", duration_sec=3600)], {"cycling": {"ftp": 295}})
    assert "gleichmässig" in md
    assert "Gruppenausfahrt" in md or "wechselnder Leistung" in md


def test_plausible_decoupling_filter():
    assert a.plausible_decoupling([2.0, -400.6, 51.0, -50.0, None, "x"]) == [2.0, -50.0]


def test_median():
    assert a._median([3, 1, 2]) == 2
    assert a._median([4, 1, 2, 3]) == 2.5
    assert a._median([]) is None
    assert a._median([None, "x"]) is None


def test_load_balance_sums_and_takes_month_end_form():
    acts = [
        _act("2026-06-05", duration_sec=3600, training_stress_score=80,
             distance_m=40000.0, elevation_gain_m=500.0),
        _act("2026-06-20", sport="running", duration_sec=1800,
             training_stress_score=40, distance_m=6000.0, elevation_gain_m=100.0),
    ]
    wellness = {
        "2026-06-05": {"ctl_fitness": 50.0, "atl_fatigue": 55.0, "form_tsb": -5.0, "ramp_rate": 3.0},
        "2026-06-30": {"ctl_fitness": 60.0, "atl_fatigue": 52.0, "form_tsb": 8.0, "ramp_rate": 5.0},
    }
    balance = a.build_load_balance(acts, wellness)["2026-06"]

    assert balance["sessions"] == 2
    assert balance["duration_sec"] == 5400
    assert balance["tss"] == 120
    assert balance["cycling_sessions"] == 1 and balance["running_sessions"] == 1
    # Form-Werte stammen vom letzten Tag des Monats, nicht vom ersten.
    assert balance["ctl_fitness"] == 60.0
    assert balance["form_tsb"] == 8.0
    assert balance["ramp_rate"] == 4.0


def test_load_balance_without_wellness():
    balance = a.build_load_balance([_act("2026-06-05", duration_sec=3600)], None)["2026-06"]
    assert "ctl_fitness" not in balance
    assert balance["sessions"] == 1


def test_zone_distribution_aggregates_and_sorts_naturally():
    acts = [
        _act("2026-06-05", hr_zones_sec={"Z1": 600, "Z2": 1200, "Z10": 60},
             power_zones_sec={"Z1": 900}, polarization_index=2.0),
        _act("2026-06-06", hr_zones_sec={"Z1": 300, "Z2": 300}, polarization_index=3.0),
    ]
    entry = a.build_zone_distribution(acts)["2026-06"]

    assert entry["hr_zones_sec"]["Z1"] == 900
    assert entry["hr_zones_sec"]["Z2"] == 1500
    # Z10 muss nach Z2 einsortiert sein, nicht alphabetisch davor.
    assert list(entry["hr_zones_sec"]) == ["Z1", "Z2", "Z10"]
    # W11: Monats-PI aus den summierten Leistungszonen, nicht Mittel der Einzelwerte.
    # Nur Z1-Zeit → keine Zeit in der hohen Zone → PI = 0 (Treff).
    assert entry["polarization_index"] == 0.0


def test_monthly_polarization_from_summed_power_zones():
    """Treff 2019: 80/5/15 % → log10(0,80/0,05 × 0,15 × 100) = 2,38 (polarisiert)."""
    acts = [
        _act("2026-06-05", power_zones_sec={"Z1": 4000, "Z2": 4000, "Z3": 300, "Z4": 200,
                                            "Z5": 1000, "Z6": 400, "Z7": 100, "SS": 250},
             polarization_index=0.0),
        _act("2026-06-07", power_zones_sec={"Z2": 0}, polarization_index=2.9),
    ]
    entry = a.build_zone_distribution(acts)["2026-06"]
    assert entry["power_three_zone_pct"] == pytest.approx((80.0, 5.0, 15.0))
    assert entry["polarization_index"] == pytest.approx(2.38, abs=0.01)
    assert a.polarization_index(80, 0, 20) == pytest.approx(round(__import__("math").log10(0.8 / 0.01 * 0.2 * 100), 2))


def test_zone_distribution_skips_months_without_zones():
    assert a.build_zone_distribution([_act("2026-06-05")]) == {}


def test_select_key_sessions_covers_distinct_reasons():
    acts = [
        _act("2026-06-05", id="hart", name="Rennen", training_stress_score=200,
             duration_sec=3600),
        _act("2026-06-06", id="lang", name="Ausfahrt", training_stress_score=90,
             duration_sec=20000),
        _act("2026-06-07", id="stark", name="Test", training_stress_score=100,
             duration_sec=3600, deep_analysis={"power_curve": {"20min": 400}}),
    ]
    picks = a.select_key_sessions(acts)
    reasons = {p["reason"] for p in picks}

    assert "Höchste Belastung" in reasons
    assert "Längste Einheit" in reasons
    assert "Bester 20-Minuten-Wert" in reasons
    # Keine Einheit doppelt.
    assert len({p["id"] for p in picks}) == len(picks)


def test_select_key_sessions_empty():
    assert a.select_key_sessions([]) == []
    assert a.select_key_sessions(None) == []


def test_wellness_monthly_aggregation():
    wellness = {
        "2026-06-01": {"hrv": 60.0, "resting_hr": 50, "sleep_hours": 7.0},
        "2026-06-15": {"hrv": 70.0, "resting_hr": 48, "sleep_hours": 8.0},
        "2026-06-30": {"hrv": 65.0, "resting_hr": 46, "sleep_hours": 7.5,
                       "ctl_fitness": 60.0, "form_tsb": 5.0},
    }
    entry = a.aggregate_wellness_monthly(wellness)["2026-06"]

    assert entry["days"] == 3
    assert entry["hrv_mean"] == 65.0
    assert entry["hrv_min"] == 60.0 and entry["hrv_max"] == 70.0
    # Form-Werte vom letzten Tag des Monats.
    assert entry["ctl_fitness"] == 60.0 and entry["form_tsb"] == 5.0


def test_wellness_monthly_handles_missing_fields():
    entry = a.aggregate_wellness_monthly({"2026-06-01": {}})["2026-06"]
    assert entry["days"] == 1
    assert entry["hrv_mean"] is None
    assert entry["hrv_min"] is None


def test_wellness_anomalies_need_enough_baseline():
    """Ohne ausreichende Vorgeschichte darf nichts als auffällig gelten."""
    wellness = {f"2026-06-{d:02d}": {"hrv": 60.0} for d in range(1, 6)}
    wellness["2026-06-06"] = {"hrv": 20.0}
    assert a.detect_wellness_anomalies(wellness) == []


def test_wellness_anomalies_detects_drop():
    wellness = {f"2026-06-{d:02d}": {"hrv": 60.0 + (d % 3)} for d in range(1, 21)}
    wellness["2026-06-21"] = {"hrv": 40.0, "resting_hr": 58, "sleep_hours": 5.0}

    anomalies = a.detect_wellness_anomalies(wellness)
    assert any(x["date"] == "2026-06-21" for x in anomalies)
    hit = next(x for x in anomalies if x["date"] == "2026-06-21")
    assert hit["deviation_pct"] < 0
    assert hit["resting_hr"] == 58


def test_wellness_anomalies_single_value_no_crash():
    """Standardabweichung 0 bzw. undefiniert darf nicht zur Division führen."""
    assert a.detect_wellness_anomalies({"2026-06-01": {"hrv": 60.0}}) == []
    flat = {f"2026-06-{d:02d}": {"hrv": 60.0} for d in range(1, 21)}
    assert a.detect_wellness_anomalies(flat) == []


def test_wellness_baseline():
    wellness = {f"2026-06-{d:02d}": {"hrv": 60.0} for d in range(1, 21)}
    baseline = a.wellness_baseline(wellness, "2026-06-21", "hrv")
    assert baseline["mean"] == 60.0
    assert baseline["days"] == 20

    # Zu wenig Vorgeschichte → kein Ergebnis statt eines unsicheren Werts.
    assert a.wellness_baseline(wellness, "2026-06-03", "hrv") == {}
    assert a.wellness_baseline({}, "2026-06-21") == {}


def test_wellness_baseline_uses_calendar_days():
    """W12: 30 Kalendertage, nicht 30 Zeilen — alte Werte vor einer Lücke zählen nicht."""
    wellness = {f"2026-03-{d:02d}": {"hrv": 20.0} for d in range(1, 29)}
    wellness.update({f"2026-06-{d:02d}": {"hrv": 60.0} for d in range(1, 21)})
    baseline = a.wellness_baseline(wellness, "2026-06-21", "hrv")
    assert baseline["mean"] == 60.0 and baseline["days"] == 20


def _hrv_series(values, start="2026-05-01"):
    from datetime import date, timedelta
    d0 = date.fromisoformat(start)
    return {(d0 + timedelta(days=i)).isoformat(): {"hrv": v} for i, v in enumerate(values)}


def test_hrv_trend_phase_detected_and_single_days_counted():
    import random
    rnd = random.Random(7)
    normal = [60 + rnd.uniform(-6, 6) for _ in range(45)]
    dip = [40 + rnd.uniform(-2, 2) for _ in range(8)]
    wellness = _hrv_series(normal + dip + normal[:10])
    phases = a.hrv_trend_phases(wellness)
    assert len(phases) == 1
    ph = phases[0]
    assert "2026-06-15" <= ph["from"] <= "2026-06-20" and ph["days"] >= 3
    assert ph["deviation_pct"] < -15
    # Überschrift nennt die echte Zahl, die Liste die deutlichsten.
    total = a.count_wellness_anomalies(wellness)
    assert total >= len(a.detect_wellness_anomalies(wellness, limit=3))
    md = "\n".join(a._md_wellness_summary(wellness))
    assert "Phasen mit gesenkter HRV (1)" in md
    assert f"Einzeltag-Ausreisser der HRV ({total} Tage" in md


def test_recovery_verdict_symmetric():
    """W13: niedrige HRV und kurzer Schlaf werden genauso gewertet wie hohe Ruhe-HF."""
    wellness = {f"2026-06-{d:02d}": {"hrv": 60.0 + (d % 3), "resting_hr": 45 + (d % 2),
                                     "sleep_hours": 7.5 + (d % 2) * 0.2} for d in range(1, 21)}
    act = {"date": "2026-06-21T08:00:00",
           "recovery_context": {"hrv": 40.0, "resting_hr": 55, "sleep_hours": 5.0}}
    md = "\n".join(a._md_recovery_state(act, wellness))
    assert md.count("(ungünstig)") == 3


def test_condense_series():
    series = [{"t": i * 10, "w": i, "hr": 100 + i} for i in range(300)]
    condensed = a.condense_series(series, max_points=30)

    assert len(condensed) == 30
    assert condensed[0]["t"] == 0
    assert all("w" in p and "hr" in p for p in condensed)


def test_condense_series_edge_cases():
    assert a.condense_series([], 60) == []
    assert a.condense_series(None, 60) == []
    short = [{"t": 0, "w": 100}, {"t": 10, "w": 110}]
    assert a.condense_series(short, 60) == short
    assert a.condense_series(short, 0) == []


def test_reference_context_compares_against_history():
    current = _act("2026-08-20", id="heute", training_stress_score=100,
                   efficiency_factor=1.80, duration_sec=3600,
                   deep_analysis={"power_curve": {"20min": 300}})
    history = [
        _act("2026-08-01", id="alt1", training_stress_score=80, efficiency_factor=1.60,
             duration_sec=3000, deep_analysis={"power_curve": {"20min": 320}}),
        _act("2026-07-15", id="alt2", training_stress_score=60, efficiency_factor=1.50,
             duration_sec=2400, deep_analysis={"power_curve": {"20min": 290}}),
    ]
    ref = a.build_reference_context(current, history, days=90)

    assert ref["sessions"] == 2
    curve_row = next(r for r in ref["curve"] if r["duration"] == "20min")
    assert curve_row["own"] == 300
    assert curve_row["best"] == 320
    assert curve_row["best_date"] == "2026-08-01"
    # Beste TSS im Zeitraum → Rang 1.
    assert ref["tss"]["rank"] == 1
    assert ref["efficiency_factor"]["rank"] == 1


def test_reference_context_ignores_future_and_other_sports():
    current = _act("2026-08-20", id="heute", training_stress_score=100)
    history = [
        _act("2026-09-01", id="zukunft", training_stress_score=500),
        _act("2026-08-01", id="lauf", sport="running", training_stress_score=500),
        _act("2026-01-01", id="zu_alt", training_stress_score=500),
    ]
    assert a.build_reference_context(current, history, days=90) == {}


def test_reference_context_without_history():
    """Ohne Cache muss der Block sauber entfallen, nicht abstürzen."""
    current = _act("2026-08-20", training_stress_score=100)
    assert a.build_reference_context(current, None) == {}
    assert a.build_reference_context(current, []) == {}
    assert a.build_reference_context({}, [current]) == {}


def test_classify_effort():
    """W7: Klassen nach den Coggan-/Intervals.icu-Zonen samt Sweetspot-Band."""
    assert a.classify_effort({"duration_sec": 30, "avg_power": 500}, ftp=250) == "Sprint / Neuromuskulär"
    assert a.classify_effort({"duration_sec": 240, "avg_power": 320}, ftp=250) == "Anaerob"   # 128 %
    assert a.classify_effort({"duration_sec": 240, "avg_power": 290}, ftp=250) == "VO2max"    # 116 %
    assert a.classify_effort({"duration_sec": 600, "avg_power": 265}, ftp=250) == "VO2max"    # 106 %
    assert a.classify_effort({"duration_sec": 600, "avg_power": 250}, ftp=250) == "Schwelle"  # 100 %
    assert a.classify_effort({"duration_sec": 900, "avg_power": 230}, ftp=250) == "Sweetspot"  # 92 %
    assert a.classify_effort({"duration_sec": 900, "avg_power": 242}, ftp=250) == "Sweetspot"  # 96,8 %
    # Ohne FTP keine Einordnung erfinden.
    assert a.classify_effort({"duration_sec": 300, "avg_power": 300}) == "Belastung"


def test_classify_effort_uses_own_zones_and_sweet_spot():
    zones = {"power_zones": [55, 75, 88, 100, 115, 140, 999], "sweet_spot_pct": [86, 94]}
    assert a.classify_effort({"duration_sec": 600, "avg_power": 238}, ftp=250, zones=zones) == "Schwelle"  # 95,2 %
    assert a.classify_effort({"duration_sec": 600, "avg_power": 220}, ftp=250, zones=zones) == "Sweetspot"
    assert a.classify_effort({"duration_sec": 120, "avg_power": 360}, ftp=250, zones=zones) == "Sprint / Neuromuskulär"


def test_classify_run_effort_by_threshold_ratio():
    """W8: Lauf nach Verhältnis zur Schwelle, Dauer nur für Sprint."""
    run = lambda pct, dur: a.classify_effort(
        {"duration_sec": dur, "avg_pace_sec_per_km": 240, "intensity_pct": pct})
    assert run(91.0, 900) == "Tempo"          # früher allein wegen 15 min „Schwelle“
    assert run(99.0, 900) == "Schwelle"
    assert run(107.0, 240) == "VO2max"
    assert run(115.0, 45) == "Sprint"
    assert run(115.0, 120) == "Anaerob"
    # Ohne Schwellenbezug keine erfundene Klasse.
    assert a.classify_effort({"duration_sec": 45, "avg_pace_sec_per_km": 200}) == "Belastung"
    # Aus Pace und Schwellengeschwindigkeit gerechnet: 4:00/km = 4,17 m/s, Schwelle 4,0 m/s.
    assert a.classify_effort({"duration_sec": 300, "avg_pace_sec_per_km": 240},
                             threshold_speed=4.0) == "VO2max"


# Werte im Format der Intervals.icu-API (Aufbau geprueft 2026-08-22).
REAL_POWER_ZONES = [55, 75, 90, 105, 120, 150, 999]     # Prozent der FTP
REAL_HR_ZONES = [117, 130, 136, 145, 149, 153, 161]     # absolut in bpm
REAL_PACE_ZONES = [77.5, 87.7, 94.3, 100.0, 103.4, 111.5, 999.0]  # Prozent der Schwelle
REAL_POWER_NAMES = ["Active Recovery", "Endurance", "Tempo", "Threshold",
                    "VO2 Max", "Anaerobic", "Neuromuscular"]


def test_power_zones_are_percentages_of_ftp():
    """power_zones kommen als Prozent der FTP, nicht als Watt.

    Ohne Umrechnung wuerde Z2 als '55-75 W' erscheinen statt korrekt als
    '162-221 W' — rechnerisch sauber, inhaltlich Unsinn.
    """
    bounds = a.parse_zone_definitions(REAL_POWER_ZONES, REAL_POWER_NAMES, reference=295)

    assert bounds["Z1"][0] == 0 and round(bounds["Z1"][1]) == 162
    assert round(bounds["Z2"][0]) == 162 and round(bounds["Z2"][1]) == 221
    assert round(bounds["Z4"][1]) == 310                      # 105 % von 295
    # Oberste Zone ist nach oben offen — 999 darf nie als Zahl erscheinen.
    assert bounds["Z7"][1] is None
    # Der Name aus der API wird mitgefuehrt.
    assert bounds["Z4"][2] == "Threshold"


def test_power_zones_without_reference_are_not_converted():
    """Ohne FTP lieber keine Angabe als eine falsche."""
    bounds = a.parse_zone_definitions(REAL_POWER_ZONES, reference=None)
    assert bounds["Z2"] == (55.0, 75.0, None)                 # unveraendert, nicht geraten


def test_hr_zones_stay_absolute():
    """hr_zones sind bereits Schlaege pro Minute und duerfen nicht umgerechnet werden."""
    bounds = a.parse_zone_definitions(REAL_HR_ZONES)
    assert bounds["Z1"] == (0.0, 117.0, None)
    assert bounds["Z2"] == (117.0, 130.0, None)
    assert bounds["Z7"][1] == 161.0                           # kein Sentinel


def test_pace_zones_convert_via_threshold_speed():
    bounds = a.parse_zone_definitions(REAL_PACE_ZONES, reference=3.9215686)
    # Zone 4 endet bei 100 % der Schwellengeschwindigkeit.
    assert round(bounds["Z4"][1], 3) == round(3.9215686, 3)
    assert bounds["Z7"][1] is None


def test_zone_bounds_from_activity_uses_activity_values():
    """Zonengrenzen stammen aus der Aktivitaet, nicht aus dem heutigen Profil."""
    activity = {
        "icu_ftp": 295,
        "icu_power_zones": REAL_POWER_ZONES,
        "power_zone_names": REAL_POWER_NAMES,
        "icu_hr_zones": REAL_HR_ZONES,
        "pace_zones": REAL_PACE_ZONES,
        "threshold_pace": 3.9215686,
    }
    bounds = a.zone_bounds_from_activity(activity)
    assert round(bounds["power"]["Z2"][1]) == 221
    assert bounds["hr"]["Z2"][1] == 130.0
    assert bounds["pace"]["Z4"][1] is not None


def test_format_zone_range():
    bounds = a.parse_zone_definitions(REAL_POWER_ZONES, REAL_POWER_NAMES, reference=295)
    assert a.format_zone_range(bounds, "Z2") == "162–221 W"
    assert a.format_zone_range(bounds, "Z7") == "ab 442 W"
    assert a.format_zone_range(bounds, "Z1") == "bis 162 W"
    # Unbekannte Zone erzeugt keine erfundene Angabe.
    assert a.format_zone_range(bounds, "SS") == ""
    assert a.format_zone_range({}, "Z1") == ""


def test_zone_label_uses_api_names():
    bounds = a.parse_zone_definitions(REAL_POWER_ZONES, REAL_POWER_NAMES, reference=295)
    assert a.zone_label(bounds, "Z4") == "Z4 Threshold"
    assert a.zone_label(bounds, "SS") == "SS"                 # ohne Name unveraendert


def test_apply_zone_names_merges_profile_names():
    """Grenzen kommen aus der Aktivitaet, Namen aus dem Profil.

    Die Aktivitaet liefert icu_power_zones ohne Namen; die sprechenden Namen stehen
    ausschliesslich in den sportSettings. Beides muss zusammenfinden.
    """
    bounds = a.parse_zone_definitions(REAL_POWER_ZONES, reference=295)
    assert bounds["Z4"][2] is None                            # aus der Aktivitaet: kein Name

    merged = a.apply_zone_names(bounds, REAL_POWER_NAMES)
    assert merged["Z4"][2] == "Threshold"
    assert merged["Z5"][2] == "VO2 Max"
    # Die Grenzen bleiben unveraendert.
    assert round(merged["Z4"][1]) == 310


def test_apply_zone_names_without_names_is_harmless():
    bounds = a.parse_zone_definitions(REAL_POWER_ZONES, reference=295)
    assert a.apply_zone_names(bounds, None) == bounds
    assert a.apply_zone_names(bounds, []) == bounds
    assert a.apply_zone_names({}, REAL_POWER_NAMES) == {}


def test_quick_markdown_shows_named_zones():
    """Im Bericht steht 'Z4 Threshold' statt nur 'Z4'."""
    act = _act("2026-08-20", duration_sec=3600, norm_power=280, avg_hr=145,
               power_zones_sec={"Z1": 600, "Z4": 1200, "SS": 300})
    act["zone_bounds"] = {"power": a.parse_zone_definitions(REAL_POWER_ZONES, reference=295),
                          "hr": {}, "pace": {}}
    profile = {"cycling": {"ftp": 295, "weight_kg": 74.5,
                           "power_zone_names": REAL_POWER_NAMES}}

    md = a.build_quick_markdown([act], profile, None)

    assert "Z4 Threshold" in md
    assert "266–310 W" in md
    # Das Ueberlappungsband wird getrennt ausgewiesen, nicht anteilig mitgezaehlt.
    assert "überlappt" in md


def test_parse_zone_definitions_tolerates_garbage():
    assert a.parse_zone_definitions(None) == {}
    assert a.parse_zone_definitions([]) == {}
    assert a.parse_zone_definitions("kaputt") == {}


def test_sweetspot_band_excluded_from_shares():
    """SS ueberlappt mit Z3/Z4 und darf die Prozentsumme nicht sprengen.

    Echte Werte einer Ausfahrt: Z1-Z7 = 7905 s bei 7911 s Fahrzeit, SS zusaetzlich
    187 s. Mit SS ergaeben die Anteile in Summe ueber 100 %.
    """
    zones = {"Z1": 5334, "Z2": 1886, "Z3": 587, "Z4": 85, "Z5": 8, "Z6": 5, "Z7": 0, "SS": 187}

    exclusive = a.exclusive_zone_times(zones)
    assert "SS" not in exclusive
    assert sum(exclusive.values()) == 7905

    overlapping = a.overlapping_zone_times(zones)
    assert overlapping == {"SS": 187}


def test_pace_zone_times_field_name():
    """Das Feld heisst pace_zone_times, nicht icu_pace_zone_times.

    Mit dem falschen Namen blieb die Pace-Zonen-Tabelle dauerhaft leer.
    """
    out = a.extract_metrics(
        {"id": 1, "type": "Run"},
        {"pace_zone_times": [4, 2334, 714, 70, 0, 0, 0]},
        [])
    assert out["session_metrics"]["pace_zones_sec"]["Z2"] == 2334
    assert out["pace_zones_basis"] == "Pace"


def test_gap_zone_times_preferred_when_configured():
    """Ist use_gap_zone_times gesetzt, rechnet intervals.icu steigungsbereinigt."""
    out = a.extract_metrics(
        {"id": 1, "type": "Run"},
        {"pace_zone_times": [4, 2334, 714, 70, 0, 0, 0],
         "gap_zone_times": [189, 1775, 831, 228, 44, 42, 13],
         "use_gap_zone_times": True},
        [])
    assert out["session_metrics"]["pace_zones_sec"]["Z2"] == 1775
    assert "GAP" in out["pace_zones_basis"]


def test_key_sessions_do_not_mix_run_and_ride_power():
    """Stryd-Laufleistung ist nicht mit Radleistung vergleichbar."""
    acts = [
        _act("2026-06-05", id="rad", name="Ausfahrt", training_stress_score=90,
             duration_sec=3600, deep_analysis={"power_curve": {"20min": 217}}),
        _act("2026-06-06", id="lauf", sport="running", name="Tempolauf",
             training_stress_score=80, duration_sec=3000,
             deep_analysis={"power_curve": {"20min": 335}}),
    ]
    picks = a.select_key_sessions(acts)
    best = [p for p in picks if "Bester 20-Minuten-Wert" in p["reason"]]

    assert best, "Kein 20-Minuten-Bestwert ausgewiesen"
    assert best[0]["id"] == "rad", "Laufleistung faelschlich als Rad-Bestwert gewaehlt"
    assert "217 W" in best[0]["detail"]


def test_key_sessions_merge_multiple_reasons():
    """Gewinnt eine Einheit mehrere Kategorien, darf keine davon verschwinden."""
    acts = [
        _act("2026-06-05", id="alles", name="Rennen", training_stress_score=200,
             duration_sec=20000, deep_analysis={"power_curve": {"20min": 400}}),
        _act("2026-06-06", id="klein", name="Rolle", training_stress_score=30,
             duration_sec=1800),
    ]
    picks = a.select_key_sessions(acts)
    top = next(p for p in picks if p["id"] == "alles")

    assert "Höchste Belastung" in top["reason"]
    assert "Bester 20-Minuten-Wert" in top["reason"]
    assert "Längste Einheit" in top["reason"]
    # Die Einheit erscheint trotzdem nur einmal.
    assert sum(1 for p in picks if p["id"] == "alles") == 1


# =========================================================================
# --- Zusammenspiel in den Markdown-Berichten ---
# =========================================================================

def test_history_markdown_tiers_activities():
    """Alte Einheiten erscheinen nur noch in den Aggregaten."""
    acts = [_act(f"2026-0{m}-10", duration_sec=3600, training_stress_score=70,
                 name=f"Einheit-M{m}") for m in (1, 4, 8)]
    md = a.build_history_markdown(acts, {"cycling": {"ftp": 250, "weight_kg": 70}},
                                  recent_days=60)

    # Die Detailtabelle führt nur die jüngsten Einheiten. Ältere dürfen weiterhin
    # als Schlüsseleinheit auftauchen — genau dafür sind Ankerpunkte gedacht.
    detail_table = md.split("Einheiten im Detail", 1)[1]
    assert "Einheit-M8" in detail_table
    assert "Einheit-M1" not in detail_table
    assert "2026-01" in md             # ... der Monat ist über die Aggregate vertreten
    assert "ältere Einheiten" in md


def test_history_markdown_survives_sparse_data():
    """Fehlende Kennzahlen dürfen nicht zum Absturz führen."""
    md = a.build_history_markdown([{"id": "1", "date": "2026-08-01T09:00:00",
                                    "sport": "cycling", "session_metrics": {}}],
                                  {}, None)
    assert "Intervals.icu Trainings-" in md

    assert a.build_history_markdown([], {}, None)
    assert a.build_history_markdown(None, {}, None)


def test_quick_markdown_includes_reference_when_history_given():
    current = _act("2026-08-20", id="heute", duration_sec=3600, norm_power=280,
                   avg_hr=145, training_stress_score=100, efficiency_factor=1.9,
                   max_power=900, polarization_index=2.1, elapsed_time_sec=4000,
                   deep_analysis={"power_curve": {"20min": 300},
                                  "power_timeseries": [{"t": i * 10, "w": 200 + i, "hr": 140}
                                                       for i in range(120)]})
    history = [_act("2026-08-01", id="alt", duration_sec=3000, training_stress_score=80,
                    efficiency_factor=1.6,
                    deep_analysis={"power_curve": {"20min": 320}})]
    profile = {"cycling": {"ftp": 250, "weight_kg": 70}}

    md = a.build_quick_markdown([current], profile, None, history_activities=history)

    assert "Einordnung" in md
    assert "des Bestwerts" in md
    assert "Verlaufsprofil" in md
    # Bislang nie ausgegebene Kennzahlen
    assert "Spitzenleistung" in md and "900 W" in md
    assert "Polarisierungsindex" in md
    assert "Standzeit" in md


def test_quick_markdown_without_history_has_no_reference():
    current = _act("2026-08-20", duration_sec=3600, norm_power=280, avg_hr=145)
    md = a.build_quick_markdown([current], {"cycling": {"ftp": 250, "weight_kg": 70}}, None)

    assert "Einordnung (Referenz" not in md
    assert "kein lokaler Verlauf" in md


def test_quick_markdown_limits_wellness_table():
    """Das breite Wellness-Fenster dient der Baseline, nicht der Ausgabe."""
    current = _act("2026-08-20", duration_sec=3600, avg_hr=145)
    current["recovery_context"] = {"hrv": 55.0}
    wellness = {f"2026-0{7 if d > 20 else 8}-{(d if d <= 20 else d - 20):02d}": {"hrv": 60.0}
                for d in range(1, 41)}

    md = a.build_quick_markdown([current], {"cycling": {"ftp": 250}}, wellness)
    # Nur die Tage um die Einheit erscheinen als Tabelle.
    assert "2026-07-01" not in md



# =========================================================================
# Detailtiefe des Quick-Exports (Schutztest)
# =========================================================================
#
# Der Quick-Export ist die Grundlage der genauen Analyse einer einzelnen Einheit.
# Seine Tiefe hing bislang an nichts als Sorgfalt: Ein `do_deep="auto"` an der
# falschen Stelle oder ein gekürztes Objekt im Bericht hätte einen unauffällig
# dünneren Bericht erzeugt — gleiche Überschriften, fehlende Substanz.
#
# Dieser Test zählt jeden Block einzeln auf. Verschwindet einer, schlägt er fehl.


def _fully_populated_activity():
    """Eine Einheit, in der jeder auswertbare Datenpunkt belegt ist."""
    return {
        "id": "9001",
        "date": "2026-08-20T14:30:00",
        "name": "Outdoor Intervallfahrt",
        "sport": "cycling",
        "type": "Ride",
        "description": "4x8 Min K3 am Berg",
        "recovery_context": {"hrv": 71.0, "resting_hr": 46, "sleep_hours": 7.6},
        "context_factors": {"tags": ["heat"], "note": "30 Grad"},
        "zone_bounds": {
            "power": {"Z1": (0, 143), "Z2": (143, 195), "Z3": (195, 234),
                      "Z4": (234, 273), "Z5": (273, 312), "Z6": (312, 390),
                      "Z7": (390, None)},
            "hr": {"Z1": (0, 130), "Z2": (130, 150), "Z4": (150, 172),
                   "Z5": (172, 190)},
        },
        "session_metrics": {
            "duration_sec": 5400,
            "elapsed_time_sec": 6000,
            "distance_m": 48000.0,
            "elevation_gain_m": 600.0,
            "avg_power": 210,
            "norm_power": 245,
            "max_power": 640,
            "polarization_index": 1.85,
            "avg_hr": 142,
            "max_hr": 178,
            "avg_cadence": 85,
            "avg_torque": 23.5,
            "training_stress_score": 115,
            "intensity_factor": 0.88,
            "variability_index": 1.16,
            "efficiency_factor": 1.72,
            "aerobic_decoupling": 2.5,
            "heart_rate_recovery": 36,
            "joules_above_ftp": 15000,
            "max_wbal_depletion": 8000,
            "feel": 4,
            "perceived_exertion": 7.5,
            "trainer": False,
            "power_zones_sec": {"Z1": 600, "Z2": 2400, "Z4": 1920, "Z5": 480,
                                "SS": 900},
            "hr_zones_sec": {"Z1": 500, "Z2": 2500, "Z4": 2000, "Z5": 400},
        },
        "intervals": [{
            "interval_number": 1, "start_offset_sec": 900, "label": "WORK 1",
            "duration_sec": 480, "avg_power": 280, "norm_power": 282,
            "intensity_pct": 107.7, "avg_hr": 165, "max_hr": 173,
            "avg_cadence": 82, "decoupling": 1.0, "is_work_interval": True,
        }],
        "deep_analysis": {
            "coasting_stats": {"pedaling_sec": 4400, "coasting_sec": 1000,
                               "pedaling_pct": 81.5, "coasting_pct": 18.5},
            "power_curve": {"5s": 650, "1m": 420, "5m": 310, "20m": 265, "60m": 230},
            "pacing_segments": [
                {"phase": "Phase 1 (0-25%)", "start_offset_sec": 0, "duration_sec": 1350,
                 "avg_power": 220, "norm_power": 240, "avg_hr": 138, "avg_cadence": 88,
                 "efficiency_factor": 1.74, "decoupling_pct": None},
                {"phase": "Phase 4 (75-100%)", "start_offset_sec": 4050, "duration_sec": 1350,
                 "avg_power": 200, "norm_power": 230, "avg_hr": 146, "avg_cadence": 82,
                 "efficiency_factor": 1.58, "decoupling_pct": 9.2},
            ],
            "detected_efforts": [
                {"start_offset_sec": 900, "duration_sec": 480, "avg_power": 280,
                 "max_power": 310, "intensity_pct": 107.7, "avg_hr": 165,
                 "max_hr": 173, "avg_cadence": 82},
            ],
            "power_distribution": {"150-175": 600, "200-225": 1800, "275-300": 1920},
            "power_timeseries": [{"t": i * 30, "w": 200 + (i % 7) * 12, "hr": 135 + (i % 5)}
                                 for i in range(180)],
        },
    }


# Jeder Eintrag: (Was der Block leistet, Textmarke im Bericht).
QUICK_EXPORT_BLOCKS = [
    ("Lesehilfe", "Lesehilfe für die Analyse"),
    ("Athleten-Profil", "Athleten-Profil & physiologische Schwellen"),
    ("Erholungs-Tagesverlauf", "Erholungs- & Form-Kontext"),
    ("Kontext & subjektives Feedback", "Kontext, Feedback & Besonderheiten"),
    ("Erholungszustand mit Baseline", "Erholungszustand am Trainingstag"),
    ("physiologische Kennzahlen", "Physiologische Kennzahlen & Belastungsmetriken"),
    ("Spitzenleistung", "Spitzenleistung (Peak)"),
    ("Polarisierungsindex", "Polarisierungsindex"),
    ("Standzeit", "Standzeit"),
    ("Freilauf-Statistik", "Tretzeit vs. Freilauf"),
    ("Einordnung gegen den Zeitraum", "Einordnung (Referenz:"),
    ("Zonen-Verteilung", "Zonen-Verteilung (Verweildauer)"),
    ("Leistungs-Zonen", "Leistungs-Zonen (Power Zones)"),
    ("Herzfrequenz-Zonen", "Herzfrequenz-Zonen (HR Zones)"),
    ("Zonengrenzen als Bereich", "234–273 W"),
    ("Sammelband getrennt ausgewiesen", "SS (überlappt)"),
    ("Pacing-Phasen", "Pacing- & Ermüdungsverlauf"),
    ("Intervall-Tabelle", "Detaillierte Intervall- & Lap-Tabelle"),
    ("Stream-Tiefenanalyse", "Stream-Tiefenanalyse & Belastungsdynamik"),
    ("Mean Maximal Power", "Mean Maximal Power"),
    ("Belastungsspitzen", "Automatisch identifizierte Belastungsspitzen"),
    ("Belastungsverteilung", "Belastungsverteilung (Watt-Histogramm)"),
    ("Verlaufsprofil", "Verlaufsprofil ("),
]


def _quick_export_fixture():
    """Bericht, Profil und Verlauf für die Detailtiefe-Prüfung."""
    profile = {
        "cycling": {
            "ftp": 260, "weight_kg": 75.0, "max_hr": 190, "age": 32,
            "vo2max": 54, "lthr": 172,
            "power_zone_names": ["Recovery", "Endurance", "Tempo", "Threshold",
                                 "VO2 Max", "Anaerobic", "Neuromuscular"],
            "hr_zone_names": ["Z1", "Z2", "Z3", "Z4", "Z5"],
        },
    }

    # Baseline braucht mindestens WELLNESS_BASELINE_MIN_DAYS Tage VOR der Einheit.
    wellness = {}
    for day in range(1, 21):
        wellness[f"2026-08-{day:02d}"] = {
            "hrv": 62.0 + (day % 3), "resting_hr": 48, "sleep_hours": 7.2,
            "ctl_fitness": 65.0, "atl_fatigue": 58.0, "form_tsb": 7.0,
        }

    history = [_act(f"2026-07-{day:02d}", duration_sec=3600, norm_power=200 + day,
                    training_stress_score=90, avg_hr=140,
                    deep_analysis={"power_curve": {"20min": 250 + day}})
               for day in range(1, 15)]

    md = a.build_quick_markdown([_fully_populated_activity()], profile, wellness,
                                history_activities=history, reference_days=90)
    return md


@pytest.mark.parametrize("purpose,marker", QUICK_EXPORT_BLOCKS,
                         ids=[p for p, _ in QUICK_EXPORT_BLOCKS])
def test_quick_export_keeps_every_detail_block(purpose, marker):
    """Jeder einzelne Block des Quick-Exports muss erhalten bleiben.

    Die Detailtiefe ist eine ausdrückliche Anforderung: Sie ist die Grundlage der
    genauen Analyse einer Trainingseinheit. Ein Bericht, dem still ein Block
    fehlt, sieht unauffällig aus und ist trotzdem unbrauchbar.
    """
    md = _quick_export_fixture()
    assert marker in md, f"Block fehlt im Quick-Export: {purpose} (Marke: {marker!r})"


def test_quick_export_stays_substantial():
    """Grobmass gegen stilles Abmagern — schlägt an, bevor Einzelmarken fehlen."""
    md = _quick_export_fixture()
    assert len(md) > 6000, f"Quick-Export unerwartet dünn: {len(md)} Zeichen"


# --------------------------------------------------------------------------
# Tagesaktuelle Körperwerte & FTP (v1.4): Gewicht von Withings, FTP drinnen/draussen
# --------------------------------------------------------------------------
from datetime import date as _date


def _wellness(days):
    """{datum: record} wie aus extract_wellness; days = [(datum, gewicht, körperfett, vo2max)]."""
    out = {}
    for day, weight, fat, vo2 in days:
        rec = {"weight_kg": weight}
        if fat is not None:
            rec["body_fat_pct"] = fat
        if vo2 is not None:
            rec["vo2max"] = vo2
        out[day] = rec
    return out


# Echte Werte vom 20.–30.09.2026: aufgefüllte Tage ohne Körperfett, Wiegetage mit.
REAL_WELLNESS = _wellness([
    ("2026-09-02", 70.1, 17.5, None),
    ("2026-09-20", 69.9, None, None), ("2026-09-21", 69.9, None, None),
    ("2026-09-22", 69.9, 16.9, None), ("2026-09-23", 69.58, 17.2, None),
    ("2026-09-24", 69.58, None, None), ("2026-09-25", 69.58, None, None),
    ("2026-09-26", 69.58, None, 68.0), ("2026-09-27", 69.58, None, None),
    ("2026-09-28", 69.58, None, None), ("2026-09-29", 68.84, 15.9, None),
    ("2026-09-30", 72.4, 16.0, None),
])


def test_extract_wellness_keeps_body_fat():
    rec = a.extract_wellness({"weight": 72.4, "bodyFat": 16.0})
    assert rec["weight_kg"] == 72.4 and rec["body_fat_pct"] == 16.0


def test_summarize_body_metrics_real_week():
    body = a.summarize_body_metrics(REAL_WELLNESS, _date(2026, 9, 30))
    assert body["weight_kg"] == 72.4 and body["weight_date"] == "2026-09-30"
    assert body["weight_measured"] is True and body["body_fat_pct"] == 16.0
    assert body["vo2max"] == 68.0 and body["vo2max_date"] == "2026-09-26"
    assert body["weight_change_28d"] == pytest.approx(72.4 - 70.1)
    assert body["weigh_ins_28d"] == 4          # 22., 23., 29., 30.09. — nicht der 02.09.
    assert 70.0 < body["weight_avg_7d"] < 71.0


def test_summarize_body_metrics_marks_filled_days():
    """Ein vom Sync übernommener Tag gilt nicht als gewogen."""
    body = a.summarize_body_metrics(REAL_WELLNESS, _date(2026, 9, 28))
    assert body["weight_kg"] == 69.58 and body["weight_measured"] is False
    assert body["last_weigh_in_date"] == "2026-09-23"


def test_summarize_body_metrics_ignores_future_and_empty():
    assert a.summarize_body_metrics({}, _date(2026, 9, 30)) == {}
    body = a.summarize_body_metrics({"2026-10-05": {"weight_kg": 60.0}, **REAL_WELLNESS},
                                    _date(2026, 9, 30))
    assert body["weight_kg"] == 72.4


FTP_PROFILE = {"cycling": {"ftp": 295, "ftp_outdoor": 295, "ftp_indoor": 285, "weight_kg": 72.4},
               "running": {"run_ftp": 370, "weight_kg": 72.4}}


def _ride(day, *, trainer, ftp=None, weight=None, curve=None, np_w=240):
    sm = {"trainer": trainer, "norm_power": np_w, "avg_power": np_w - 10}
    if ftp:
        sm["ftp_w"] = ftp
    if weight:
        sm["weight_kg"] = weight
    act = {"id": day, "date": f"{day}T08:00:00", "sport": "cycling",
           "type": "VirtualRide" if trainer else "Ride", "session_metrics": sm}
    if curve:
        act["deep_analysis"] = {"power_curve": curve}
    return act


def test_activity_ftp_prefers_value_of_the_day():
    assert a.activity_ftp(_ride("2026-09-30", trainer=True, ftp=285), FTP_PROFILE) == 285


def test_activity_ftp_falls_back_by_environment():
    """Alte Cache-Einträge ohne icu_ftp: drinnen Indoor-, draussen Outdoor-FTP."""
    assert a.activity_ftp(_ride("2026-09-30", trainer=True), FTP_PROFILE) == 285
    assert a.activity_ftp(_ride("2026-09-30", trainer=False), FTP_PROFILE) == 295
    assert a.activity_ftp({"sport": "running", "type": "Run"}, FTP_PROFILE) == 370
    # Rohdaten aus der API (vor extract_metrics) funktionieren ebenso.
    assert a.activity_ftp({"type": "VirtualRide", "icu_ftp": 280, "trainer": True}) == 280


def test_activity_weight_order():
    assert a.activity_weight(_ride("2026-09-23", trainer=True, weight=69.6), FTP_PROFILE) == 69.6
    # ohne eigenes Gewicht: Wellness des Tages, dann Profil
    assert a.activity_weight(_ride("2026-09-23", trainer=True), FTP_PROFILE, REAL_WELLNESS) == 69.58
    assert a.activity_weight(_ride("2025-01-01", trainer=True), FTP_PROFILE, REAL_WELLNESS) == 72.4


def test_extract_metrics_keeps_weight_and_ftp_of_the_day():
    act = a.extract_metrics({"id": "i1", "type": "VirtualRide", "start_date_local": "2026-09-30T07:00:00"},
                            {"icu_weight": 72.4, "icu_ftp": 285, "icu_rolling_ftp": 287,
                             "trainer": True, "moving_time": 3600}, [])
    sm = act["session_metrics"]
    assert (sm["weight_kg"], sm["ftp_w"], sm["eftp_w"]) == (72.4, 285, 287)


def test_detect_efforts_without_ftp_returns_nothing():
    """Ohne FTP wäre die ganze Fahrt ein einziger Effort — lieber gar keiner."""
    assert a.detect_efforts([250] * 600, None, None) == []
    assert a.detect_efforts([250] * 600, None, 0) == []


def test_weight_progression_uses_weight_of_the_day():
    acts = [
        _ride("2026-09-10", trainer=False, ftp=295, curve={"5min": 350, "20min": 300}),
        _ride("2026-09-23", trainer=True, ftp=285, curve={"5min": 340, "20min": 290}),
    ]
    prog = a.build_weight_progression(acts, REAL_WELLNESS)
    sep = prog["2026-09"]
    assert (sep["ftp_outdoor"], sep["ftp_indoor"]) == (295, 285)
    assert sep["weigh_ins"] == 5
    # 20 min: 290 W / 69.58 kg (23.09.) — der 10.09. hat kein Wellness-Gewicht und fällt raus.
    assert sep["wkg_20min"] == pytest.approx(290 / 69.58, abs=0.01)
    assert sep["ftp_wkg_indoor"] == pytest.approx(285 / sep["weight_mean"], abs=0.01)


def test_weight_progression_skips_edge_month_without_rides():
    wellness = {"2026-06-30": {"weight_kg": 68.8}, **REAL_WELLNESS}
    prog = a.build_weight_progression([], wellness)
    assert "2026-06" not in prog and "2026-09" in prog


def test_mmp_season_best_wkg_uses_weight_of_the_day():
    heavy = _ride("2026-09-01", trainer=False, weight=80.0, curve={"20min": 320})
    light = _ride("2026-09-20", trainer=False, weight=64.0, curve={"20min": 300})
    prog = a.build_mmp_progression([heavy, light], weight_kg=70.0)
    assert prog["cycling"]["season_best"]["20min"] == 320
    # 300 W bei 64 kg sind 4.69 W/kg — besser als 320 W bei 80 kg (4.00).
    assert prog["cycling"]["season_best_wkg"]["20min"] == pytest.approx(4.69, abs=0.01)


PROFILE_V14 = {
    "cycling": {"ftp": 295, "ftp_outdoor": 295, "ftp_indoor": 285, "w_prime": 18500, "p_max": 970,
                "weight_kg": 72.4, "max_hr": 161, "age": 42, "vo2max": 68.0, "lthr": 146},
    "running": {"run_ftp": 370, "threshold_pace_sec_per_km": 255, "weight_kg": 72.4,
                "max_hr": 161, "age": 42, "lthr": 150},
    "body": a.summarize_body_metrics(REAL_WELLNESS, _date(2026, 9, 30)),
    "sources": {"weight": "Intervals.icu Wellness", "vo2max": "Intervals.icu Wellness",
                "max_hr": "Intervals.icu", "age": "Intervals.icu"},
}


def test_profile_header_shows_current_values():
    md = "\n".join(a._md_athlete_profile(PROFILE_V14))
    assert "72.4 kg" in md and "gewogen am 2026-09-30" in md and "Körperfett 16.0 %" in md
    assert "FTP draussen: 295 W (4.07 W/kg)" in md
    assert "FTP drinnen (Rolle): 285 W (3.94 W/kg)" in md
    assert "VO2max: 68 (Garmin-Schätzung vom 2026-09-26)" in md
    assert "Max HF: 161 bpm" in md and "Alter: 42" in md
    assert "Profileintrag" not in md


def test_profile_header_marks_manual_values_and_missing_weight():
    profile = {"cycling": {"vo2max": 63.0}, "running": {}, "sources": {"vo2max": "Profileintrag"}}
    md = "\n".join(a._md_athlete_profile(profile))
    assert "VO2max: 63 *(Profileintrag)*" in md
    assert "Gewicht**: - *(kein Wert in Intervals.icu)*" in md


def test_quick_export_shows_weight_per_day_and_activity():
    act = _ride("2026-09-29", trainer=True, ftp=285, weight=68.84,
                curve={"5min": 330, "20min": 280})
    act["name"] = "Rolle"
    md = a.build_quick_markdown([act], PROFILE_V14, REAL_WELLNESS)
    assert "| Datum | Gewicht |" in md
    assert "68.8 kg (gewogen, KF 15.9 %)" in md          # Wiegetag in der Wellness-Tabelle
    assert "69.6 kg |" in md                             # aufgefüllter Tag ohne Markierung
    assert "**FTP am Trainingstag** | 285 W (drinnen)" in md
    assert "**Tagesgewicht** | 68.8 kg · NP 3.49 W/kg" in md
    assert "W/kg bei 68.8 kg" in md


def test_history_has_weight_section():
    acts = [_ride("2026-09-23", trainer=True, ftp=285, weight=69.58, curve={"5min": 340, "20min": 290})]
    md = a.build_history_markdown(acts, PROFILE_V14, REAL_WELLNESS)
    assert "## ⚖️ Gewicht & Leistungsgewicht (Monatswerte)" in md
    assert "| 2026-09 |" in md
    assert "FTP drinnen (Rolle): 285 W" in md
    assert "Gewicht am Tag der Einheit" in md


def test_old_cache_entry_without_new_fields_still_gets_weight():
    """Cache vor v1.4: kein weight_kg/ftp_w — W/kg kommt aus Wellness bzw. Profil-FTP."""
    old = _ride("2026-09-23", trainer=True, curve={"20min": 290})
    md = a.build_quick_markdown([old], PROFILE_V14, REAL_WELLNESS)
    assert "**FTP am Trainingstag** | 285 W (drinnen)" in md
    assert "**Tagesgewicht** | 69.6 kg" in md


# =========================================================================
# --- Audit-Verifikation (Paket 1: Berechnungen, Schema & Edge-Cases) ---
# =========================================================================

def test_downsample_to_condense_to_md_series_profile_end_to_end():
    """Echte Zeitreihen aus downsample_series / downsample_pace_series ('t_min', 'avg_w',
    'avg_hr', 'pace_sec_per_km') müssen in condense_series und _md_series_profile
    vollständig mit Zeitstempel, Leistung/Pace und HF ausgegeben werden."""
    watts = [220] * 180
    hr = [145] * 180
    power_ts = a.downsample_series(watts, hr)
    lines_power = "\n".join(a._md_series_profile({"power_timeseries": power_ts}))
    assert "220 W" in lines_power
    assert "145" in lines_power
    assert "01:30" in lines_power

    # Auch für lange Reihen (> 60 Buckets), die condense_series zusammenfasst:
    long_watts = [250] * 2400
    long_hr = [152] * 2400
    long_ts = a.downsample_series(long_watts, long_hr)
    assert len(long_ts) == 80
    condensed = a.condense_series(long_ts, max_points=60)
    assert len(condensed) == 60
    assert condensed[0]["w"] == 250 and condensed[0]["hr"] == 152
    assert condensed[1]["t"] > 0

    # Lauf-Zeitreihe aus downsample_pace_series:
    speed = [4.0] * 180  # 4.0 m/s = 250 s/km = 4:10/km
    pace_ts = a.downsample_pace_series(speed, hr)
    lines_pace = "\n".join(a._md_series_profile({"pace_timeseries": pace_ts}))
    assert "4:10/km" in lines_pace
    assert "Pace & Herzfrequenz" in lines_pace


def test_hr_and_cadence_zero_dropouts_do_not_skew_ef_or_averages():
    """Sensor-Aussetzer (0 bpm HF, 0 rpm Kadenz) und NaN dürfen EF/Durchschnitt nicht verzerren."""
    watts = [200] * 300
    # 50 Sekunden 0 bpm Sensor-Dropout am Anfang, danach konstant 150 bpm
    hr = [0] * 50 + [150] * 250
    cad = [0] * 50 + [90] * 250

    segs = a.compute_pacing_segments(watts, hr=hr, cadence=cad, n_segments=4)
    assert len(segs) == 4
    # Phase 1 hatte 50s Dropout + 25s mit 150 bpm -> Ø HF muss 150 bpm sein, nicht 50 bpm!
    assert segs[0]["avg_hr"] == 150
    assert segs[0]["avg_cadence"] == 90
    assert segs[0]["efficiency_factor"] == round(200 / 150, 2)
    assert segs[3]["decoupling_pct"] == 0.0

    # NaN und bool in safe_cast / Streams abfangen
    assert a.safe_cast(float("nan"), float) is None
    assert a.safe_cast(float("inf"), float) is None
    assert a.safe_cast(True, int) is None


def test_zero_tss_and_missing_ctl_do_not_render_as_dash_or_none():
    """TSS = 0 darf nicht zu '-' werden, und fehlende CTL/ATL-Werte nicht zu 'None'."""
    act = _act("2026-09-20", duration_sec=1800, training_stress_score=0, avg_power=100, avg_hr=110)
    md_quick = a.build_quick_markdown([act], PROFILE_V14, {})
    assert "| **Training Stress Score (TSS)** | 0 |" in md_quick

    # Wellness-Eintrag nur mit Gewicht (ohne CTL/ATL/TSB) darf kein 'None' in Tabellen drucken
    wellness_weight_only = {"2026-09-20": {"weight_kg": 69.0, "stress": 0.0}}
    md_hist = a.build_history_markdown([act], PROFILE_V14, wellness_weight_only)
    assert "None" not in md_hist
    assert "| 0 |" in md_hist


def test_endurance_filter_if_075_and_requires_if():
    """W4: IF ≤ 0,75 (Coggan-Z2), Einheiten ohne IF zählen nicht."""
    def act(if_value):
        return {"session_metrics": {"duration_sec": 3600, "intensity_factor": if_value,
                                    "efficiency_factor": 1.5, "avg_hr": 130}}
    assert a.is_endurance_session(act(0.70))
    assert not a.is_endurance_session(act(0.80))
    assert not a.is_endurance_session(act(None))


def test_weight_means_use_real_weigh_days():
    """W16: fortgeschriebene Tage ohne Körperfett zählen nicht ins 7-Tage-Mittel."""
    wellness = {f"2026-09-{d:02d}": {"weight_kg": 70.0} for d in range(20, 31)}
    wellness["2026-09-25"] = {"weight_kg": 68.0, "body_fat_pct": 15.0}
    wellness["2026-09-29"] = {"weight_kg": 68.4, "body_fat_pct": 15.2}
    body = a.summarize_body_metrics(wellness, _date(2026, 9, 30))
    assert body["weight_avg_7d"] == pytest.approx(68.2)


def test_zone_bounds_need_reference():
    """W18: ohne FTP keine Leistungsgrenzen (sonst „55–75 W“)."""
    bounds = a.zone_bounds_from_activity({"icu_power_zones": [55, 75, 90, 105, 120, 150, 999]})
    assert bounds["power"] == {}


def test_load_balance_shows_ramp_rate():
    """W20: Rampenrate als eigene Spalte."""
    md = "\n".join(a._md_load_balance({"2026-06": {
        "sessions": 3, "duration_sec": 7200, "tss": 150, "distance_m": 0, "elevation_gain_m": 0,
        "cycling_sessions": 3, "running_sessions": 0, "ctl_fitness": 50.0, "atl_fatigue": 60.0,
        "form_tsb": -10.0, "ramp_rate": 4.25}}))
    assert "Rampenrate" in md and "| +4.2 |" in md


def test_non_finite_values_render_as_dash():
    """W23: kein „-inf%“ und keine ungefilterte Entkopplung von −400 %."""
    assert a.fmt_number(float("-inf"), ".1f", "%") == "-"
    assert a.fmt_number(float("nan")) == "-"
    act = {"id": 1, "date": "2026-06-01T08:00:00", "sport": "cycling", "name": "x",
           "session_metrics": {"duration_sec": 3600, "aerobic_decoupling": -400.6},
           "intervals": [{"interval_number": 1, "label": "a", "duration_sec": 60,
                          "decoupling": float("-inf"), "intensity_pct": float("inf")}]}
    md = a.build_quick_markdown([act], {}, {})
    assert "inf" not in md
    assert "-400.6% (unplausibel, Messartefakt)" in md


def test_befinden_text_one_to_four():
    """W14/Befinden: 1–4, 1 = bestens; Wert und Wort mit Halbgeviertstrich."""
    assert a.befinden_text("fatigue", 1) == "1 – frisch"
    assert a.befinden_text("soreness", 4) == "4 – stark"
    assert a.befinden_text("stress", 2.0) == "2 – normal"
    assert a.befinden_text("mood", 3) == "3 – mäßig"
    assert a.befinden_text("motivation", 4) == "4 – gering"
    assert a.befinden_text("injury", 4) == "4 – verletzt"
    assert "\u2013" in a.befinden_text("fatigue", 2)
    assert not hasattr(a, "wellness_scale_text") and not hasattr(a, "WELLNESS_SCALES")


def test_befinden_text_raw_value_outside_scale():
    """Alles außerhalb von 1–4 (oder nicht ganzzahlig, bool, nicht endlich) nur als Rohwert."""
    assert a.befinden_text("fatigue", 7) == "7"
    assert a.befinden_text("fatigue", 0) == "0"
    assert a.befinden_text("stress", 22.0) == "22.0"
    assert a.befinden_text("stress", 2.5) == "2.5"
    assert a.befinden_text("mood", True) == "True"
    assert a.befinden_text("mood", float("nan")) == "nan"
    assert a.befinden_text("unbekannt", 2) == "2"


def _befinden_md(wellness):
    act = {"id": 1, "date": "2026-06-10T08:00:00", "sport": "cycling", "name": "x",
           "session_metrics": {"duration_sec": 3600}}
    return a.build_quick_markdown([act], {}, wellness)


def test_wellness_context_without_befinden_has_no_columns_and_no_scale():
    md = _befinden_md({"2026-06-10": {"hrv": 60.0, "resting_hr": 48, "ctl_fitness": 50.0}})
    assert ("| Datum | Gewicht | Schlaf | HRV | Ruhe-HF | SpO2 | CTL (Fitness) | ATL (Ermüdung) "
            "| Form (TSB) | Notiz |") in md
    assert "Befinden = Selbsteinschätzung" not in md
    assert "| Stress |" not in md and "Befinden / Notiz" not in md


def test_wellness_context_shows_only_filled_befinden_columns():
    wellness = {"2026-06-09": {"hrv": 61.0, "fatigue": 2, "readiness": 70, "comments": "kurz"},
                "2026-06-10": {"hrv": 60.0, "injury": 1}}
    md = _befinden_md(wellness)
    assert ("| Datum | Gewicht | Schlaf | HRV | Ruhe-HF | SpO2 | CTL (Fitness) | ATL (Ermüdung) "
            "| Form (TSB) | Müdigkeit | Beschwerden | Notiz |") in md
    assert "|" + " :--- |" * 12 in md
    assert "| 2026-06-09 | - | - | 61.0 | - | - | - | - | - | 2 – normal | - | Readiness: 70; kurz |" in md
    assert "| 2026-06-10 | - | - | 60.0 | - | - | - | - | - | - | 1 – keine | - |" in md
    assert ("Befinden = Selbsteinschätzung 1–4, 1 = bestens: "
            "Müdigkeit frisch/normal/müde/erschöpft; Beschwerden keine/leicht/deutlich/verletzt") in md
    assert "Muskelkater" not in md and "Stimmung" not in md


def test_wellness_context_raw_befinden_value_outside_scale():
    md = _befinden_md({"2026-06-10": {"stress": 22.0, "mood": 5}})
    assert "| Stress | Stimmung | Notiz |" in md
    assert "| 22.0 | 5 | - |" in md


def test_history_stress_mean_one_decimal_on_befinden_scale():
    """Verlauf: Stress ist die 1–4-Skala → Spalte „Stress Ø (1–4)“ mit einer Nachkommastelle."""
    wellness = {"2026-06-01": {"stress": 1.0}, "2026-06-02": {"stress": 2.0},
                "2026-06-03": {"hrv": 60.0}}
    md = "\n".join(a._md_wellness_summary(wellness))
    assert "| Schlafscore | Stress Ø (1–4) | CTL |" in md
    assert "| 1.5 |" in md
    assert "| Stress Ø |" not in md


def test_extract_wellness_takes_injury():
    out = a.extract_wellness({"injury": 3, "motivation": 2})
    assert out["injury"] == 3 and isinstance(out["injury"], int)
    assert out["motivation"] == 2
    assert "injury" not in a.extract_wellness({"injury": None})


def test_form_before_uses_previous_day():
    """W9: Form vor der Einheit = Vortageswert."""
    wellness = {"2026-06-09": {"ctl_fitness": 50.0, "atl_fatigue": 55.0, "form_tsb": -5.0},
                "2026-06-10": {"ctl_fitness": 51.0, "atl_fatigue": 62.0, "form_tsb": -11.0}}
    act = {"date": "2026-06-10T08:00:00"}
    assert a.form_before(act, wellness)["tsb"] == -5.0
    assert "Form vor der Einheit (Vortag)**: TSB -5.0" in "\n".join(a._md_form_before(act, wellness))


def test_phase_ef_column_only_from_20_minutes():
    """W2: Spalte heisst „EF-Änderung ggü. Phase 1“ und erscheint erst ab 20 min."""
    segs = [{"phase": "Phase 1", "start_offset_sec": 0, "duration_sec": 150, "efficiency_factor": 1.5,
             "decoupling_pct": None},
            {"phase": "Phase 2", "start_offset_sec": 150, "duration_sec": 150, "efficiency_factor": 1.4,
             "decoupling_pct": 6.7}]
    def md_for(duration):
        act = {"id": 1, "date": "2026-06-01T08:00:00", "sport": "cycling", "name": "x",
               "session_metrics": {"duration_sec": duration},
               "deep_analysis": {"pacing_segments": segs}}
        return a.build_quick_markdown([act], {}, {})
    assert "EF-Änderung ggü. Phase 1" in md_for(600)
    assert "+6.7%" not in md_for(600)
    assert "+6.7%" in md_for(3600)


# --------------------------------------------------------------------------
# HRV-Streams: DFA α1 und Atemfrequenz
# --------------------------------------------------------------------------
def _hrv_streams(n=600):
    """α1 fällt linear mit HF und Leistung: 0,75 bei 150 bpm / 250 W (Sekunde 500)."""
    alpha = [1.25 - i / 1000 for i in range(n)] + [None, 3.0, True]
    hr = [100 + i / 10 for i in range(n)] + [150, 150, 150]
    watts = [100 + i * 0.3 for i in range(n)] + [250, 250, 250]
    resp = [None] * 10 + [20.0, 22.0, 30.0, 100.0]
    return [{"type": "dfa_a1", "data": alpha}, {"type": "heartrate", "data": hr},
            {"type": "watts", "data": watts}, {"type": "respiration", "data": resp}]


def test_summarize_hrv_streams_dfa_respiration_and_hrvt1():
    s = a.summarize_hrv_streams(_hrv_streams())
    assert s["dfa_a1_valid_sec"] == 600           # None, 3,0 und bool fallen heraus
    assert s["dfa_a1_avg"] == 0.95
    assert s["dfa_a1_above_hrvt1_sec"] == 500
    assert s["dfa_a1_below_hrvt2_sec"] == 0
    assert s["hrvt1_hr"] == 150
    assert s["hrvt1_power"] == 250
    assert s["respiration_avg"] == 24.0           # 100 /min ist unplausibel
    assert s["respiration_max"] == 30.0


def test_hrvt1_needs_intensity_span_and_clear_decline():
    """Gleichmässige Erholungsfahrt: α1 schwankt um 0,75, HF/Leistung fast konstant → keine Schwelle."""
    import math as _m
    n = 900
    alpha = [0.75 + 0.4 * _m.sin(i * 0.7) for i in range(n)]
    steady = [{"type": "dfa_a1", "data": alpha},
              {"type": "heartrate", "data": [100 + i % 7 for i in range(n)]},
              {"type": "watts", "data": [130 + i % 13 for i in range(n)]}]
    s = a.summarize_hrv_streams(steady)
    assert s["dfa_a1_valid_sec"] == n
    assert "hrvt1_hr" not in s and "hrvt1_power" not in s
    # breite Spanne, aber α1 hängt nicht von der Intensität ab → ebenfalls keine Schwelle
    wide = [{"type": "dfa_a1", "data": alpha},
            {"type": "heartrate", "data": [100 + i / 15 for i in range(n)]},
            {"type": "watts", "data": [100 + i * 0.2 for i in range(n)]}]
    s = a.summarize_hrv_streams(wide)
    assert "hrvt1_hr" not in s and "hrvt1_power" not in s


def test_summarize_hrv_streams_without_threshold_crossing_or_data():
    above = [{"type": "dfa_a1", "data": [1.0 + i / 10000 for i in range(400)]},
             {"type": "heartrate", "data": [120 + i / 10 for i in range(400)]}]
    s = a.summarize_hrv_streams(above)
    assert s["dfa_a1_above_hrvt1_sec"] == 400
    assert "hrvt1_hr" not in s                    # keine Extrapolation über die Schwelle
    assert a.summarize_hrv_streams([{"type": "dfa_a1", "data": [0.8] * 30}]) == {}
    assert a.summarize_hrv_streams(None) == {}


def test_wants_hrv_streams_reads_stream_types():
    assert a.wants_hrv_streams({"stream_types": ["time", "watts", "dfa_a1"]})
    assert a.wants_hrv_streams({"stream_types": ["respiration"]})
    assert not a.wants_hrv_streams({"stream_types": ["time", "watts", "heartrate"]})
    assert not a.wants_hrv_streams({})


def test_extract_metrics_takes_interval_dfa_and_hrv_summary():
    laps = [{"type": "WORK", "moving_time": 300, "average_dfa_a1": 0.823, "average_respiration": 27.46},
            {"type": "RECOVERY", "moving_time": 120, "average_dfa_a1": None}]
    res = a.extract_metrics({"id": 1, "type": "VirtualRide"}, {}, laps,
                            hrv_summary={"dfa_a1_avg": 0.9, "dfa_a1_valid_sec": 400})
    assert res["intervals"][0]["avg_dfa_a1"] == 0.82
    assert res["intervals"][0]["avg_respiration"] == 27.5
    assert "avg_dfa_a1" not in res["intervals"][1]
    assert res["session_metrics"]["dfa_a1_avg"] == 0.9
    plain = a.extract_metrics({"id": 1, "type": "VirtualRide"}, {}, laps[1:])
    assert "dfa_a1_avg" not in plain["session_metrics"]


def test_markdown_shows_hrv_rows_and_columns_only_with_data():
    def act(with_hrv):
        iv = {"interval_number": 1, "label": "Work", "duration_sec": 300, "avg_power": 250,
              "is_work_interval": True}
        sm = {"duration_sec": 3600, "avg_power": 200}
        if with_hrv:
            iv.update(avg_dfa_a1=0.82, avg_respiration=27.5)
            sm.update(dfa_a1_avg=0.91, dfa_a1_valid_sec=3000, dfa_a1_above_hrvt1_sec=2400,
                      dfa_a1_below_hrvt2_sec=60, hrvt1_hr=142, hrvt1_power=205,
                      respiration_avg=26.3, respiration_max=41.0)
        return {"id": 1, "date": "2026-06-01T08:00:00", "sport": "cycling", "name": "x",
                "session_metrics": sm, "intervals": [iv]}
    md = a.build_quick_markdown([act(True)], {}, {})
    assert "| **DFA α1 Ø (Messzeit)** | 0.91 (50min gültig) | **Zeit α1 > 0,75 / < 0,5** | 40min / 1min |" in md
    assert "| **HRVT1-Schätzung (α1 = 0,75)** | 142 bpm / 205 W | **Atemfrequenz Ø / Max** | 26.3 / 41.0 pro min |" in md
    assert "| Decoupling | Ø α1 | Ø AF |" in md
    assert "| - | 0.82 | 27.5 |" in md
    plain = a.build_quick_markdown([act(False)], {}, {})
    assert "DFA α1" not in plain and "Ø α1" not in plain and "Atemfrequenz" not in plain


def test_torque_is_derived_from_power_and_cadence_when_missing():
    assert a.derived_torque(200, 90) == 21.2          # 200 W / (2π · 90/60) = 21,22 Nm
    assert a.derived_torque(200, None) is None
    assert a.derived_torque(0, 90) is None
    assert a.derived_torque(True, 90) is None

    def md(sm, sport="cycling"):
        act = {"id": 1, "date": "2026-06-01T08:00:00", "sport": sport, "type": "VirtualRide", "name": "x",
               "session_metrics": sm}
        return a.build_quick_markdown([act], {}, {})
    # Auch eine bereits gespeicherte Einheit (ohne avg_torque) zeigt den Näherungswert.
    assert "90 rpm / 21.2 Nm (aus Ø Leistung/TF berechnet)" in md({"avg_power": 200, "avg_cadence": 90})
    assert "90 rpm / 23.0 Nm |" in md({"avg_power": 200, "avg_cadence": 90, "avg_torque": 23.0})
    assert "- rpm / - |" in md({"avg_power": 200})


def test_coasting_row_names_the_real_environment():
    def md(act_type):
        act = {"id": 1, "date": "2026-06-01T08:00:00", "sport": "cycling", "type": act_type, "name": "x",
               "session_metrics": {"duration_sec": 3600},
               "deep_analysis": {"coasting_stats": {"pedaling_sec": 3500, "pedaling_pct": 97.2,
                                                    "coasting_sec": 100, "coasting_pct": 2.8}}}
        return a.build_quick_markdown([act], {}, {})
    assert "| **Umgebung** | Rolle / Smart-Trainer (drinnen) |" in md("VirtualRide")
    assert "| **Umgebung** | Strasse (draussen) |" in md("Ride")
    assert "Outdoor-Dynamik" not in md("VirtualRide")
