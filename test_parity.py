"""Prüft, dass Desktop- und Android-Version inhaltlich gleich arbeiten.

Dieses Projekt ist in der Vergangenheit genau hier auseinandergelaufen: Der
Quick-Export holte auf Android Wellness-Daten für einen einzigen Tag, während der
Desktop drei Tage Vorlauf nahm — beides sah für sich genommen sinnvoll aus, ergab
aber zwei unterschiedliche Produkte.

Die Tests vergleichen deshalb Konstanten und Verhalten beider Versionen direkt
gegeneinander. Eine Abweichung ist ein Fehler, kein Plattformunterschied.
"""
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.abspath(__file__))
ANDROID = os.path.join(ROOT, "android_app")
for _path in (ROOT, ANDROID):
    if _path not in sys.path:
        sys.path.insert(0, _path)

import intervals_analysis as analysis
import export_support


@pytest.fixture(scope="module")
def desktop():
    """Das Desktop-Modul. Wird übersprungen, wenn customtkinter fehlt (z.B. in CI)."""
    return pytest.importorskip("intervalls_history_ai")


@pytest.fixture(scope="module")
def android_api():
    return pytest.importorskip("services.intervals_api")


@pytest.fixture(scope="module")
def android_quick():
    return pytest.importorskip("ui.quick_view")


# =========================================================================
# Konstanten
# =========================================================================

def test_wellness_lead_days_match(desktop, android_quick):
    """Beide Versionen brauchen dasselbe Fenster für die Erholungs-Baseline."""
    assert desktop.WELLNESS_LEAD_DAYS == android_quick.WELLNESS_LEAD_DAYS
    # Muss die Mindestanforderung der Baseline-Berechnung übertreffen.
    assert desktop.WELLNESS_LEAD_DAYS >= analysis.WELLNESS_BASELINE_MIN_DAYS


def test_reference_days_match(desktop, android_quick):
    assert desktop.REFERENCE_DAYS == android_quick.REFERENCE_DAYS


def test_throttle_and_flush_shared(android_quick):
    """Die Taktung stammt aus dem gemeinsamen Modul, nicht aus zwei Kopien."""
    from ui import export_helpers
    assert export_helpers.THROTTLE_SECONDS == export_support.THROTTLE_SECONDS
    assert export_helpers.CACHE_FLUSH_INTERVAL == export_support.CACHE_FLUSH_INTERVAL


# =========================================================================
# Verhalten
# =========================================================================

SPORT_SETTINGS_SAMPLES = [
    {},
    {"power_zones": [150, 200, 250, 300]},
    {"powerZones": [150, 200], "hrZones": [120, 140, 160]},
    {"zones": [{"id": "Z1", "min": 0, "max": 150}]},
    {"power_zones": [], "hr_zones": None},
    {"pace_zones": [300, 280, 260]},
]


@pytest.mark.parametrize("settings", SPORT_SETTINGS_SAMPLES)
def test_zone_definitions_identical(desktop, android_api, settings):
    """Beide Versionen müssen Zonengrenzen gleich einlesen."""
    assert desktop._zone_definitions(settings) == android_api._zone_definitions(settings)


def test_zone_definitions_never_invent_values(desktop, android_api):
    """Ohne gelieferte Zonen darf nichts erfunden werden."""
    for settings in ({}, {"ftp": 250}, {"power_zones": []}):
        assert desktop._zone_definitions(settings) == {}
        assert android_api._zone_definitions(settings) == {}


def test_both_use_shared_power_curve_parser(desktop, android_api):
    """Die Kurven-Zuordnung darf nicht erneut doppelt implementiert werden."""
    response = {"secs": [5, 300, 1200], "watts": [900, 350, 300]}
    expected = analysis.power_curve_from_response(response)

    assert expected["20min"] == 300

    import intervals_api
    source = open(intervals_api.__file__, encoding="utf-8").read()
    assert "power_curve_from_response" in source, "Parser fehlt in intervals_api"


def test_both_pass_history_to_quick_markdown(desktop, android_quick):
    """Ohne Cache-Übergabe fehlt die Einordnung — auf beiden Plattformen."""
    for module, name in ((desktop, "Desktop"), (android_quick, "Android")):
        source = open(module.__file__, encoding="utf-8").read()
        assert "history_activities=" in source, f"{name} übergibt den Verlauf nicht"


def test_both_backfill_power_curves(desktop, android_quick):
    """Der Nachlauf muss in beiden Versionen laufen, sonst driften die Caches."""
    from ui import export_helpers
    assert hasattr(desktop.IntervalsFetcherApp, "_backfill_power_curves")
    assert hasattr(export_helpers, "backfill_power_curves")

    history_source = open(os.path.join(ANDROID, "ui", "history_view.py"), encoding="utf-8").read()
    assert "backfill_power_curves" in history_source


@pytest.fixture(scope="module")
def bundler():
    sys.path.insert(0, ANDROID)
    return pytest.importorskip("prepare_bundle")


def test_every_imported_root_module_is_staged(bundler):
    """Kein Modul aus dem Projekt-Root darf im Bundle fehlen.

    Genau hier ist es schiefgegangen: `export_support.py` kam spaeter dazu und
    stand nicht in der damals hartkodierten Liste. Der Build lief fehlerfrei
    durch, die App stuerzte erst auf dem Geraet mit
    "ModuleNotFoundError: No module named 'export_support'" ab.
    """
    discovered = set(bundler.discover_shared_modules())

    # Alle Importe der App-Quellen einsammeln und gegen die Erkennung pruefen.
    root_modules = {f[:-3] for f in os.listdir(ROOT)
                    if f.endswith(".py") and not f.startswith("test_")}

    sources = [os.path.join(ANDROID, f) for f in ("main.py", "config.py")]
    for package in ("services", "ui"):
        for dirpath, dirnames, filenames in os.walk(os.path.join(ANDROID, package)):
            dirnames[:] = [d for d in dirnames if d != "__pycache__"]
            sources += [os.path.join(dirpath, f) for f in filenames if f.endswith(".py")]
    # ... einschliesslich der gestageten Module selbst (transitive Importe).
    sources += [os.path.join(ROOT, m) for m in discovered]

    missing = set()
    for path in sources:
        for name in bundler._imported_names(path):
            if name in root_modules and f"{name}.py" not in discovered:
                missing.add(f"{name}.py  (importiert in {os.path.basename(path)})")

    assert not missing, f"Nicht gestagete Module: {sorted(missing)}"


def test_known_shared_modules_are_discovered(bundler):
    """Die bekannten gemeinsamen Module muessen erkannt werden."""
    discovered = set(bundler.discover_shared_modules())
    for expected in ("intervals_analysis.py", "app_paths.py", "secure_store.py",
                     "export_support.py", "app_log.py"):
        assert expected in discovered, f"{expected} wurde nicht erkannt"


def test_tests_are_never_staged(bundler):
    """Testdateien duerfen nie ins Bundle geraten."""
    assert not [m for m in bundler.discover_shared_modules() if m.startswith("test_")]


def test_json_export_is_off_by_default_in_both(desktop, android_quick):
    """Die JSON-Datei ist ein Zusatzformat und darf nicht ungefragt entstehen.

    Fuer NotebookLM genuegen die Markdown-Dateien.
    """
    import config
    assert config.DEFAULT_CONFIG["export_json"] is False

    # Desktop: gleiche Vorgabe in der GUI-Variablen (ohne Fenster pruefbar ueber
    # den Quelltext, da die Variable erst in __init__ entsteht).
    source = open(desktop.__file__, encoding="utf-8").read()
    assert "self.export_json_var = ctk.BooleanVar(value=False)" in source


def test_json_export_gated_in_both(desktop, android_quick):
    """Beide Versionen duerfen JSON nur bei aktivierter Einstellung schreiben."""
    desktop_source = open(desktop.__file__, encoding="utf-8").read()
    assert "_write_optional_json" in desktop_source
    assert "if not self.export_json_var.get():" in desktop_source

    quick_source = open(android_quick.__file__, encoding="utf-8").read()
    assert quick_source.count('conf.get("export_json", False)') >= 2, \
        "Quick- und Master-Export muessen beide auf die Einstellung pruefen"


def test_json_export_settings_switch_exists(android_quick):
    """Die Einstellung muss in der Android-Oberflaeche erreichbar und speicherbar sein."""
    settings_path = os.path.join(ANDROID, "ui", "settings_view.py")
    source = open(settings_path, encoding="utf-8").read()
    assert "export_json_switch" in source
    assert '"export_json": self.export_json_switch.value' in source


def test_profiles_carry_the_same_running_threshold_keys(desktop, android_api):
    """Beide Versionen muessen die Schwellen-Pace in beiden Schreibweisen fuehren.

    Der Bericht liest `threshold_pace_sec_per_km`, die Tiefenanalyse `threshold_speed`.
    Auf Android fehlte die erste — die Schwellen-Pace stand dort als '-' im Bericht,
    waehrend der Desktop '4:15/km' zeigte.
    """
    profile = android_api.build_profile(
        {"run_threshold_pace": "4:15"},
        {"running": {"threshold_speed": 3.9215686}})

    assert profile["running"]["threshold_speed"] is not None
    assert profile["running"]["threshold_pace_sec_per_km"] == 255

    # Beide Schluessel muessen zueinander passen.
    speed = profile["running"]["threshold_speed"]
    assert abs(1000.0 / speed - profile["running"]["threshold_pace_sec_per_km"]) < 1.0


def test_both_compute_pace_curve_for_power_runs(desktop, android_api):
    """Läufe mit Stryd-Power sollen zusätzlich die Pace-Auswertung erhalten."""
    import intervals_api
    source = open(intervals_api.__file__, encoding="utf-8").read()
    analyze = source.split("_analyze_streams", 1)[1].split("def ", 2)[0]
    assert "compute_pace_curve" in analyze, "Pace-Kurve fehlt im Power-Zweig von intervals_api"


# =========================================================================
# Gemeinsamer Nachlauf
# =========================================================================

def test_backfill_fills_only_missing_curves():
    cache = {"activities": [
        {"id": "a", "sport": "cycling"},
        {"id": "b", "sport": "cycling", "deep_analysis": {"power_curve": {"20min": 300}}},
        {"id": "c", "sport": "running"},
    ]}
    calls = []

    def fetch(act_id):
        calls.append(act_id)
        return {"20min": 280}

    filled = export_support.backfill_power_curves(fetch, cache, throttle=0)

    assert filled == 1
    assert calls == ["a"]                                    # b hat schon eine, c ist ein Lauf
    assert cache["activities"][0]["deep_analysis"]["power_curve"] == {"20min": 280}
    assert cache["activities"][1]["deep_analysis"]["power_curve"] == {"20min": 300}


def test_backfill_respects_cancel():
    cache = {"activities": [{"id": str(i), "sport": "cycling"} for i in range(10)]}
    calls = []

    def fetch(act_id):
        calls.append(act_id)
        return {"20min": 300}

    # Nach dem ersten Aufruf abbrechen.
    export_support.backfill_power_curves(
        fetch, cache, should_cancel=lambda: len(calls) >= 1, throttle=0)

    assert len(calls) == 1


def test_backfill_survives_fetch_errors():
    cache = {"activities": [{"id": "a", "sport": "cycling"}, {"id": "b", "sport": "cycling"}]}

    def fetch(act_id):
        if act_id == "a":
            raise RuntimeError("Netzfehler")
        return {"20min": 300}

    filled = export_support.backfill_power_curves(fetch, cache, throttle=0)

    assert filled == 1                                       # b wurde trotzdem gefüllt
    assert "deep_analysis" not in cache["activities"][0]


def test_backfill_empty_cache():
    assert export_support.backfill_power_curves(lambda i: {}, {}, throttle=0) == 0
    assert export_support.backfill_power_curves(lambda i: {}, {"activities": []}, throttle=0) == 0


# =========================================================================
# Schnellabruf: Detailtiefe und Reihenfolge
# =========================================================================
#
# Der Schnellabruf ("Nach dem Training", ein Klick) muss dieselbe Detailtiefe
# liefern wie der ausgewählte Quick-Export. Zwei Fehler wären dabei still —
# der Bericht sähe unauffällig aus und wäre trotzdem dünner:
#
# 1. `do_deep="auto"` statt `do_deep=True`: strukturierte Indoor-Workouts
#    verlören ihre Tiefenanalyse (keine Bestwerte-Kurve, keine
#    Belastungsspitzen, kein Verlaufsprofil).
# 2. Zuerst kürzen, dann berichten: Der Bericht entstünde aus beschnittenen
#    Objekten.
#
# Beide werden hier festgenagelt, statt sich auf Sorgfalt zu verlassen.


def _function_source(path: str, func_name: str) -> str:
    """Quelltext genau einer Funktion — ohne die Nachbarn."""
    source = open(path, encoding="utf-8").read()
    head = f"def {func_name}("
    assert head in source, f"{func_name} nicht gefunden in {os.path.basename(path)}"

    body = source.split(head, 1)[1]
    # Bis zur naechsten Funktion auf gleicher oder geringerer Einrueckung.
    lines = body.splitlines()
    collected = []
    for line in lines[1:]:
        if line.startswith("    def ") or (line and not line[0].isspace()):
            break
        collected.append(line)
    return "\n".join(collected)


# Seit 1.5.0 arbeitet der Android-Schnellabruf anders (letzte 7 Tage frisch,
# Nachlauf, Historie und Detailarchiv im selben Lauf; Ablauf in
# export_support.run_one_click). Der Desktop behält den bisherigen Ablauf
# (Entscheidung E6 im Audit 12/2026). Die Quelltext-Prüfungen des alten Ablaufs
# gelten deshalb nur noch für den Desktop; Android prüfen die Tests unten und
# android_app/test_audit_robustness.py am Verhalten.
QUICKSYNC_SOURCES = [
    ("Desktop", os.path.join(ROOT, "intervalls_history_ai.py"), "_run_quicksync_task"),
]
ANDROID_QUICKSYNC = (os.path.join(ANDROID, "ui", "quick_view.py"), "_run_quicksync_task")


@pytest.mark.parametrize("name,path,func", QUICKSYNC_SOURCES,
                         ids=[s[0] for s in QUICKSYNC_SOURCES])
def test_quicksync_runs_at_full_depth(name, path, func):
    """Der Schnellabruf muss mit voller Tiefenanalyse arbeiten."""
    body = _function_source(path, func)
    assert "do_deep=True" in body, f"{name}: Schnellabruf ohne volle Tiefenanalyse"
    assert 'do_deep="auto"' not in body, \
        f"{name}: 'auto' laesst strukturierte Indoor-Workouts still ohne Tiefenanalyse"


@pytest.mark.parametrize("name,path,func", QUICKSYNC_SOURCES,
                         ids=[s[0] for s in QUICKSYNC_SOURCES])
def test_quicksync_reports_before_it_trims(name, path, func):
    """Erst das Dossier aus den vollen Objekten, dann die gekuerzten Kopien."""
    body = _function_source(path, func)
    assert "build_quick_markdown" in body, f"{name}: kein Quick-Dossier"
    assert ("strip_timeseries" in body or "upsert_cache_activities" in body), f"{name}: Cache wird nicht gefuellt"
    cache_token = "upsert_cache_activities" if "upsert_cache_activities" in body else "strip_timeseries"
    assert body.index("build_quick_markdown") < body.index(cache_token), \
        f"{name}: gekuerzt, bevor berichtet wurde — genau der stille Detailverlust"


@pytest.mark.parametrize("name,path,func", QUICKSYNC_SOURCES,
                         ids=[s[0] for s in QUICKSYNC_SOURCES])
def test_quicksync_fills_the_cache(name, path, func):
    """Ohne Cache-Eintrag gaelten dieselben Einheiten beim naechsten Mal erneut als neu."""
    body = _function_source(path, func)
    assert "select_new_activities" in body, f"{name}: erkennt neue Einheiten nicht"


def test_android_quicksync_uses_shared_pipeline():
    """Android: ein gemeinsamer, testbarer Ablauf statt Logik in der Oberfläche."""
    body = _function_source(*ANDROID_QUICKSYNC)
    assert "run_one_click" in body
    assert "save_cb=self.storage.save_cache" in body, "Zwischenstände müssen gesichert werden"
    assert body.index("_training_plan_files(") < body.index("export_helpers.run_one_click("), \
        "Der Plan muss auch ohne Einheit in der Woche aktualisiert werden"


def test_android_pipeline_runs_at_full_depth():
    body = _function_source(os.path.join(ROOT, "export_support.py"), "process_full_depth")
    assert "do_deep=True" in body
    assert 'do_deep="auto"' not in body


# =========================================================================
# Neue Einheiten erkennen
# =========================================================================

def _raw(act_id, date):
    return {"id": act_id, "start_date_local": f"{date}T09:00:00", "type": "Ride"}


def test_select_new_activities_skips_what_is_cached():
    cached = [{"id": "a"}, {"id": "b"}]
    fresh = export_support.select_new_activities(
        [_raw("a", "2026-08-20"), _raw("c", "2026-08-22"), _raw("b", "2026-08-21")],
        cached)

    assert [a["id"] for a in fresh] == ["c"]


def test_select_new_activities_returns_newest_first_and_caps():
    activities = [_raw(str(i), f"2026-08-{i:02d}") for i in range(1, 11)]
    fresh = export_support.select_new_activities(activities, [], limit=3)

    assert [a["id"] for a in fresh] == ["10", "9", "8"]


def test_select_new_activities_compares_ids_as_text():
    """Die API liefert Zahlen, der Cache Strings — sonst gilt alles als neu."""
    fresh = export_support.select_new_activities(
        [_raw(12345, "2026-08-20")], [{"id": "12345"}])

    assert fresh == []


def test_select_new_activities_empty_inputs():
    assert export_support.select_new_activities([], []) == []
    assert export_support.select_new_activities(None, None) == []


# =========================================================================
# Kuerzen fuer den Cache
# =========================================================================

def test_strip_timeseries_leaves_the_original_untouched():
    """Der Bericht entsteht aus dem Original — es darf nicht mitgekuerzt werden."""
    original = {"id": "1", "deep_analysis": {
        "power_curve": {"20min": 300},
        "power_timeseries": [{"t": 0, "w": 200}],
    }}

    trimmed = export_support.strip_timeseries(original)

    assert "power_timeseries" not in trimmed["deep_analysis"]
    assert "power_timeseries" in original["deep_analysis"], \
        "Original wurde mitgekuerzt — der Quick-Export verloere still seine Tiefe"
    assert trimmed["deep_analysis"]["power_curve"] == {"20min": 300}


def test_both_versions_trim_identically():
    """Eine Implementierung, zwei Apps — keine zweite Kopie mit eigenem Verhalten."""
    from ui import export_helpers
    original = {"id": "1", "deep_analysis": {
        "power_curve": {"20min": 300},
        "power_timeseries": [{"t": 0, "w": 200}],
    }}

    assert export_helpers.strip_timeseries(original) == \
        export_support.strip_timeseries(original)
    assert "power_timeseries" in original["deep_analysis"]


# =========================================================================
# Kurven-Nachlauf: nicht ewig dasselbe versuchen
# =========================================================================

def test_backfill_marks_units_without_a_curve():
    """Antwortet die API ohne Kurve, wird das vermerkt statt endlos wiederholt."""
    cache = {"activities": [{"id": "a", "sport": "cycling"}]}
    calls = []

    def fetch(act_id):
        calls.append(act_id)
        return {}

    assert export_support.backfill_power_curves(fetch, cache, throttle=0) == 0
    assert cache["activities"][0][export_support.NO_CURVE_FLAG] is True
    assert calls == ["a"]

    # Zweiter Lauf ueber denselben Cache: kein einziger Aufruf mehr.
    calls.clear()
    assert export_support.backfill_power_curves(fetch, cache, throttle=0) == 0
    assert calls == [], "Einheiten ohne Kurve wurden erneut angefragt"


def test_backfill_does_not_mark_on_network_errors():
    """Ein Aussetzer ist kein Beleg dafuer, dass es die Kurve nicht gibt."""
    cache = {"activities": [{"id": "a", "sport": "cycling"}]}

    def fetch(act_id):
        raise RuntimeError("Netzfehler")

    export_support.backfill_power_curves(fetch, cache, throttle=0)

    assert export_support.NO_CURVE_FLAG not in cache["activities"][0]


def test_backfill_saves_even_when_only_marks_were_set():
    """Ohne Sicherung waere der Vermerk beim naechsten Start wieder weg."""
    cache = {"activities": [{"id": "a", "sport": "cycling"}]}
    saved = []

    export_support.backfill_power_curves(
        lambda act_id: {}, cache, save_cb=saved.append, throttle=0)

    assert saved, "Vermerk wurde nicht gesichert"


def test_marker_does_not_leak_into_the_history_export():
    """Der Vermerk ist ein internes Merkmal, kein Exportinhalt."""
    act = {"id": "a", "sport": "cycling", export_support.NO_CURVE_FLAG: True}
    assert export_support.NO_CURVE_FLAG not in analysis.optimize_activity_for_history(act)


# =========================================================================
# Belegt statt behauptet: der Schnellabruf-Bericht IST der Quick-Export
# =========================================================================

def _deep_activity():
    """Einheit mit Tiefenanalyse samt Zeitreihe."""
    return {
        "id": "9001", "date": "2026-08-20T14:30:00", "name": "Intervallfahrt",
        "sport": "cycling", "type": "Ride",
        "session_metrics": {
            "duration_sec": 5400, "avg_power": 210, "norm_power": 245,
            "max_power": 640, "avg_hr": 142, "max_hr": 178,
            "training_stress_score": 115, "intensity_factor": 0.88,
            "power_zones_sec": {"Z1": 600, "Z2": 2400, "Z4": 1920},
        },
        "deep_analysis": {
            "power_curve": {"5s": 650, "1m": 420, "5m": 310, "20m": 265},
            "detected_efforts": [{"start_offset_sec": 900, "duration_sec": 480,
                                  "avg_power": 280, "max_power": 310,
                                  "intensity_pct": 107.7, "avg_hr": 165}],
            "power_distribution": {"200-225": 1800, "275-300": 1920},
            "power_timeseries": [{"t": i * 30, "w": 200 + (i % 7) * 12,
                                  "hr": 135 + (i % 5)} for i in range(180)],
        },
    }


def _without_generation_stamp(markdown: str) -> str:
    """Blendet die Zeitangabe aus — sie unterscheidet sich sekundenweise."""
    return "\n".join(line for line in markdown.splitlines()
                     if not line.startswith("*Generiert am:"))


def test_quicksync_report_is_identical_to_the_quick_export():
    """Die zugesagte Detailtiefe — gemessen, nicht versprochen.

    Beide Wege erzeugen denselben Bericht. Der Unterschied liegt allein darin,
    dass der Schnellabruf danach eine gekuerzte Kopie im Cache ablegt. Wuerde er
    stattdessen zuerst kuerzen, faellt dieser Vergleich auseinander.
    """
    import copy
    import json as _json

    profile = {"cycling": {"ftp": 260, "weight_kg": 75.0, "max_hr": 190}}

    # Weg A — der bisherige, vom Nutzer geprüfte Quick-Export.
    quick = analysis.build_quick_markdown(
        [copy.deepcopy(_deep_activity())], profile, {}, reference_days=90)

    # Weg B — der Schnellabruf: erst berichten, dann fuer den Cache kuerzen.
    processed = [copy.deepcopy(_deep_activity())]
    schnellabruf = analysis.build_quick_markdown(
        processed, profile, {}, reference_days=90)
    cached = [export_support.strip_timeseries(p) for p in processed]

    assert _without_generation_stamp(schnellabruf) == _without_generation_stamp(quick)

    # Und die Reihenfolge stimmt: Cache gekuerzt, Arbeitskopie vollstaendig.
    assert "power_timeseries" not in _json.dumps(cached)
    assert "power_timeseries" in _json.dumps(processed)


def test_trimmed_cache_keeps_series_profile():
    """Seit 1.5.0 behaelt der Cache das verdichtete Verlaufsprofil (60 Stuetzpunkte).

    Frueher kostete das Kuerzen den Verlaufsblock. Jetzt bleibt er erhalten, damit
    das Detailarchiv ihn ohne neuen Abruf zeigen kann; die Sekunden-Zeitreihe
    selbst verschwindet weiterhin aus dem Cache.
    """
    import copy
    import json as _json

    profile = {"cycling": {"ftp": 260, "weight_kg": 75.0, "max_hr": 190}}

    voll = analysis.build_quick_markdown(
        [copy.deepcopy(_deep_activity())], profile, {}, reference_days=90)

    verkuerzt = [export_support.strip_timeseries(copy.deepcopy(_deep_activity()))]
    aus_cache = analysis.build_quick_markdown(verkuerzt, profile, {}, reference_days=90)

    block = "#### Verlaufsprofil ("
    assert block in voll
    assert block in aus_cache
    assert "power_timeseries" not in _json.dumps(verkuerzt)
    assert analysis.SERIES_PROFILE_KEY in _json.dumps(verkuerzt)


# =========================================================================
# Flet-API: keine Argumente, die es nicht mehr gibt
# =========================================================================
#
# Teuer gelernt: `BottomSheet(is_scroll_controlled=..., enable_drag=...)` stammt
# aus einer aelteren Flet-Fassung. In 0.86 heissen die Argumente `scrollable` und
# `draggable`. Der Aufruf steht in einem Klick-Handler, also fiel das weder beim
# Bauen noch beim Start auf — der Kontext-Knopf warf auf dem Geraet einen
# TypeError, und zwar erst beim Antippen.
#
# Diese Tests finden solche Faelle statisch, ohne die Oberflaeche zu starten.

import ast as _ast
import inspect as _inspect

import flet as _ft


def _flet_calls(path):
    """Alle ft.X(...)-Aufrufe einer Datei als (Zeile, Pfadteile, Argumentnamen)."""
    tree = _ast.parse(open(path, encoding="utf-8").read(), filename=path)

    for node in _ast.walk(tree):
        if not isinstance(node, _ast.Call):
            continue

        parts, cur = [], node.func
        while isinstance(cur, _ast.Attribute):
            parts.append(cur.attr)
            cur = cur.value
        if not isinstance(cur, _ast.Name) or cur.id != "ft":
            continue

        parts.reverse()
        yield node.lineno, parts, [kw.arg for kw in node.keywords if kw.arg]


def _ui_sources():
    paths = [os.path.join(ANDROID, "main.py")]
    for folder in ("ui", "services"):
        for dirpath, dirnames, filenames in os.walk(os.path.join(ANDROID, folder)):
            dirnames[:] = [d for d in dirnames if d != "__pycache__"]
            paths += [os.path.join(dirpath, f) for f in filenames if f.endswith(".py")]
    return paths


def test_no_unknown_flet_arguments():
    """Jedes benannte Argument muss die installierte Flet-Fassung kennen."""
    pytest.importorskip("flet")

    problems, checked = [], 0
    for path in _ui_sources():
        rel = os.path.relpath(path, ANDROID)
        for lineno, parts, kwargs in _flet_calls(path):
            target = _ft
            try:
                for part in parts:
                    target = getattr(target, part)
            except AttributeError:
                problems.append(f"{rel}:{lineno}  ft.{'.'.join(parts)} gibt es nicht")
                continue

            if not callable(target):
                continue
            try:
                sig = _inspect.signature(target)
            except (ValueError, TypeError):
                continue
            if any(p.kind == p.VAR_KEYWORD for p in sig.parameters.values()):
                continue

            checked += 1
            for name in kwargs:
                if name not in sig.parameters:
                    problems.append(
                        f"{rel}:{lineno}  ft.{'.'.join(parts)}(...) kennt '{name}' nicht")

    assert checked > 100, f"Nur {checked} Flet-Aufrufe gefunden — prueft der Test noch etwas?"
    assert not problems, "Veraltete Flet-Argumente:\n  " + "\n  ".join(problems)


def test_context_sheet_opens_without_touching_the_screen():
    """Das Kontext-Sheet muss sich bauen lassen — der Fehler kam erst beim Klick.

    Der statische Test oben faende ein falsches Argument; dieser hier faende
    zusaetzlich alles, was beim Zusammenbauen schiefgeht.
    """
    pytest.importorskip("flet")
    from ui.context_sheet import show_context_bottom_sheet

    shown = []

    class FakePage:
        """Genug Seite, um ein Sheet entgegenzunehmen."""

        def show_dialog(self, control):
            shown.append(control)

        def pop_dialog(self):
            pass

        def update(self):
            pass

    show_context_bottom_sheet(
        FakePage(), act_name="Intervallfahrt", act_date="2026-08-20",
        current_data={"tags": ["heat"], "note": "30 Grad"},
        on_save_cb=lambda data: None)

    assert shown, "Es wurde kein Bottom-Sheet geoeffnet"
    sheet = shown[0]
    # Die Hoehe von 540 gilt nur, wenn die Halbhoehen-Grenze aufgehoben ist.
    assert sheet.scrollable is True


def test_upsert_cache_activities_overwrites_existing_and_appends_new():
    import export_support

    cached = [
        {"id": "1", "start_date_local": "2026-08-20T10:00:00", "name": "Old Name", "deep_analysis": {"power_curve": {"5s": 500}}},
        {"id": "2", "start_date_local": "2026-08-19T10:00:00", "name": "Ride 2"},
    ]
    new_acts = [
        {"id": "1", "start_date_local": "2026-08-20T10:00:00", "name": "Updated Name", "deep_analysis": {"power_curve": {"5s": 550}, "power_timeseries": [100]*10}},
        {"id": "3", "start_date_local": "2026-08-21T10:00:00", "name": "New Ride 3", "deep_analysis": {"pace_timeseries": [200]*10}},
    ]

    result = export_support.upsert_cache_activities(cached, new_acts)

    assert len(result) == 3
    assert [a["id"] for a in result] == ["3", "1", "2"]
    
    act1 = next(a for a in result if a["id"] == "1")
    assert act1["name"] == "Updated Name"
    assert act1["deep_analysis"]["power_curve"] == {"5s": 550}
    assert "power_timeseries" not in act1["deep_analysis"]

    act3 = next(a for a in result if a["id"] == "3")
    assert "pace_timeseries" not in act3["deep_analysis"]


def test_desktop_ensure_export_path_writable(desktop, tmp_path):
    class FakeApp:
        def __init__(self, path):
            self.path_var = type("Var", (), {"get": lambda s: str(path)})()
            self.errors = []

        def safe_messagebox(self, title, msg, is_error=False):
            self.errors.append((title, msg))

    # Gültiges beschreibbares Verzeichnis
    app = FakeApp(tmp_path / "valid_export")
    assert desktop.IntervalsFetcherApp._ensure_export_path_writable(app) is True
    assert not app.errors

    # Leerer Pfad
    app_empty = FakeApp("")
    assert desktop.IntervalsFetcherApp._ensure_export_path_writable(app_empty) is False
    assert len(app_empty.errors) == 1


# =========================================================================
# Trainingsplan (geplante Workouts aus dem Kalender)
# =========================================================================
#
# Der Plan läuft an drei Stellen je App mit: eigener Button, Schnellabruf und
# Quick-Export der ausgewählten Einheiten. Fehlt er an einer davon, steht in Drive
# ein veralteter Plan — ohne dass es jemand merkt.

def test_plan_file_name_and_default_match(desktop):
    from config import PLAN_MD_DATA_FILE_NAME, DEFAULT_CONFIG
    assert desktop.PLAN_MD_DATA_FILE_NAME == PLAN_MD_DATA_FILE_NAME == "gemini_training_plan.md"
    assert (export_support.normalize_plan_days(DEFAULT_CONFIG["plan_days_ahead"])
            == export_support.PLAN_DAYS_DEFAULT)


DESKTOP_PATH = os.path.join(ROOT, "intervalls_history_ai.py")
QUICK_VIEW_PATH = os.path.join(ANDROID, "ui", "quick_view.py")

PLAN_CALLERS = [
    ("Desktop-Button", DESKTOP_PATH, "_run_plan_export_task", "_write_training_plan"),
    ("Desktop-Schnellabruf", DESKTOP_PATH, "_run_quicksync_task", "_training_plan_line"),
    ("Desktop-Quick-Export", DESKTOP_PATH, "_run_quick_export_task", "_training_plan_line"),
    ("Android-Button", QUICK_VIEW_PATH, "_plan_export_task", "export_helpers.export_training_plan"),
    ("Android-Schnellabruf", QUICK_VIEW_PATH, "_run_quicksync_task", "_training_plan_files"),
    ("Android-Quick-Export", QUICK_VIEW_PATH, "_export_task", "_training_plan_files"),
]


@pytest.mark.parametrize("name,path,func,token", PLAN_CALLERS, ids=[c[0] for c in PLAN_CALLERS])
def test_every_export_path_writes_the_plan(name, path, func, token):
    assert token in _function_source(path, func), f"{name}: Trainingsplan wird nicht exportiert"


def test_plan_helpers_use_the_shared_export():
    """Beide Apps bauen den Plan über denselben Ablauf — sonst driften die Dateien."""
    assert "export_support.export_training_plan" in _function_source(DESKTOP_PATH, "_write_training_plan")
    helpers = os.path.join(ANDROID, "ui", "export_helpers.py")
    assert "export_support.export_training_plan" in _function_source(helpers, "export_training_plan")
    assert "_training_plan_files" not in _function_source(QUICK_VIEW_PATH, "_plan_export_task"), \
        "Der Button soll Fehler zeigen, nicht als Randnotiz schlucken"


@pytest.mark.parametrize("name,path,func", QUICKSYNC_SOURCES,
                         ids=[s[0] for s in QUICKSYNC_SOURCES])
def test_quicksync_exports_the_plan_even_without_new_units(name, path, func):
    """Der Plan ändert sich unabhängig vom Training — er muss vor dem Ausstieg laufen."""
    body = _function_source(path, func)
    assert body.index("training_plan") < body.index("if not new_acts"), \
        f"{name}: Ohne neue Einheit bliebe der Plan veraltet"
