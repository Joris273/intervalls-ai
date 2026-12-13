"""Tests zum Audit 12/2026: Datenerhalt, Drive-Dubletten, abgelaufene Anmeldung,
vorübergehende Netzfehler und 1-Klick-Auswahl.

Ausführen zusammen mit den übrigen Suiten:
    PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 python -m pytest test_intervals_analysis.py \
        test_training_plan.py test_parity.py android_app/test_mobile_app.py \
        android_app/test_audit_robustness.py -q -p no:cacheprovider
"""
import json
import os
import sys
from datetime import date

import pytest
import requests

APP_DIR = os.path.dirname(os.path.abspath(__file__))
PARENT_DIR = os.path.abspath(os.path.join(APP_DIR, ".."))
for _path in (APP_DIR, PARENT_DIR):
    if _path not in sys.path:
        sys.path.insert(0, _path)

import export_support
import intervals_analysis as analysis
from services.storage_service import StorageService
from services.intervals_api import IntervalsApiService, IntervalsApiError
from services.gdrive_sync import GDriveSyncService, GDriveError, FILE_IDS_STORAGE_KEY
from services import oauth_pkce


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("FLET_APP_STORAGE_DATA", str(tmp_path))
    return tmp_path


# =========================================================================
# T2: Konfiguration wird nach einem Lesefehler nicht still überschrieben
# =========================================================================

def test_unreadable_config_is_preserved_before_any_write(data_dir):
    storage = StorageService(base_dir=str(data_dir))
    storage.save_all({"api_key": "geheim", "athlete_id": "i1"})
    config_path = storage.secure_config_file
    with open(config_path, "wb") as f:
        f.write(b"kaputt-und-nicht-entschluesselbar")

    fresh = StorageService(base_dir=str(data_dir))
    fresh.set("theme_mode", "light")

    copies = [n for n in os.listdir(data_dir) if ".corrupt-" in n]
    assert copies, "die unlesbare Datei muss vor dem Schreiben gesichert werden"
    with open(os.path.join(data_dir, copies[0]), "rb") as f:
        assert f.read() == b"kaputt-und-nicht-entschluesselbar"


def test_unreadable_config_falls_back_to_backup(data_dir):
    storage = StorageService(base_dir=str(data_dir))
    storage.save_all({"api_key": "erste"})
    storage.save_all({"athlete_id": "i42"})  # zweite Fassung: .bak = erste Fassung
    assert os.path.exists(storage.secure_config_file + ".bak")
    with open(storage.secure_config_file, "wb") as f:
        f.write(b"defekt")

    errors = []
    fresh = StorageService(base_dir=str(data_dir), on_error=errors.append)
    assert fresh.get("api_key") == "erste"
    assert any("Sicherung" in e for e in errors)

    # Weiterarbeiten baut auf der Sicherung auf, die defekte Datei bleibt als Kopie.
    fresh.set("athlete_id", "i43")
    again = StorageService(base_dir=str(data_dir))
    assert again.get("api_key") == "erste" and again.get("athlete_id") == "i43"


def test_config_write_blocked_when_copy_fails(data_dir, monkeypatch):
    storage = StorageService(base_dir=str(data_dir))
    storage.save_all({"api_key": "geheim"})
    with open(storage.secure_config_file, "wb") as f:
        f.write(b"defekt")
    original = open(storage.secure_config_file, "rb").read()

    fresh = StorageService(base_dir=str(data_dir))
    monkeypatch.setattr(fresh, "_preserve_unreadable", lambda *a, **k: None)
    assert not os.path.exists(storage.secure_config_file + ".bak")
    assert fresh.save_all({"theme_mode": "light"}) is False
    assert open(storage.secure_config_file, "rb").read() == original


def test_save_all_reports_success(data_dir):
    storage = StorageService(base_dir=str(data_dir))
    assert storage.save_all({"api_key": "x"}) is True


# =========================================================================
# T3: defekter Cache wird beiseitegelegt, letzte Sicherung geladen
# =========================================================================

def _act(act_id, day, **extra):
    base = {"id": act_id, "start_date_local": f"{day}T08:00:00", "type": "VirtualRide",
            "sport": "cycling"}
    base.update(extra)
    return base


def test_corrupt_cache_uses_backup_and_keeps_file(data_dir):
    storage = StorageService(base_dir=str(data_dir))
    assert storage.save_cache({"activities": [_act("a1", "2026-12-01")]})
    assert storage.save_cache({"activities": [_act("a1", "2026-12-01"), _act("a2", "2026-12-02")]})
    with open(storage.local_cache_file, "w", encoding="utf-8") as f:
        f.write("{abgeschnitten")

    errors = []
    fresh = StorageService(base_dir=str(data_dir), on_error=errors.append)
    data = fresh.load_cache()
    assert [a["id"] for a in data["activities"]] == ["a1"]
    assert any(".corrupt-" in n for n in os.listdir(data_dir))
    assert errors


def test_cache_migration_drops_no_curve_flag_once_and_keeps_copy(data_dir):
    storage = StorageService(base_dir=str(data_dir))
    legacy = {"activities": [_act("a1", "2026-11-01", power_curve_unavailable=True,
                                  decoupling=float("inf"))]}
    with open(storage.local_cache_file, "w", encoding="utf-8") as f:
        json.dump(legacy, f)

    data = storage.load_cache()
    act = data["activities"][0]
    assert export_support.NO_CURVE_FLAG not in act
    assert act["decoupling"] is None
    assert data["meta"]["schema"] == export_support.CACHE_SCHEMA_VERSION
    assert os.path.exists(storage.local_cache_file + ".pre-v2")

    # Zweites Laden: nichts mehr zu tun, Vermerke aus neuen Läufen bleiben stehen.
    data["activities"][0][export_support.NO_CURVE_FLAG] = True
    storage.save_cache(data)
    again = StorageService(base_dir=str(data_dir)).load_cache()
    assert again["activities"][0][export_support.NO_CURVE_FLAG] is True


# =========================================================================
# T1/T6: vorübergehende Fehler markieren nichts dauerhaft
# =========================================================================

class _Resp:
    def __init__(self, status, payload=None):
        self.status_code = status
        self._payload = payload if payload is not None else {}
        self.headers = {}
        self.text = json.dumps(self._payload)

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.exceptions.HTTPError(response=self)


class _RoutedSession:
    """Antwortet je nach URL-Endung; ein Eintrag 'net' simuliert einen Netzfehler."""

    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def get(self, url, params=None, timeout=None):
        self.calls.append(url)
        for suffix, answer in self.routes.items():
            if url.endswith(suffix):
                if answer == "net":
                    raise requests.exceptions.ConnectionError("offline")
                status, payload = answer
                return _Resp(status, payload)
        return _Resp(404)


@pytest.fixture
def no_sleep(monkeypatch):
    import intervals_api as shared_api
    monkeypatch.setattr(shared_api.time, "sleep", lambda _s: None)


def test_power_curve_network_error_is_raised_not_flagged(no_sleep):
    api = IntervalsApiService()
    session = _RoutedSession({"/power-curve": "net"})
    with pytest.raises(IntervalsApiError):
        api.fetch_power_curve_only(session, "a1")

    cache = {"activities": [_act("a1", "2026-12-01")]}
    filled = export_support.backfill_power_curves(
        lambda act_id: api.fetch_power_curve_only(session, act_id), cache, throttle=0)
    assert filled == 0
    assert export_support.NO_CURVE_FLAG not in cache["activities"][0]


def test_power_curve_404_is_permanent(no_sleep):
    api = IntervalsApiService()
    session = _RoutedSession({"/power-curve": (404, {})})
    assert api.fetch_power_curve_only(session, "a1") == {}


def _activity_routes(streams):
    return {
        "/activity/a1": (200, {"id": "a1", "icu_ftp": 250}),
        "/activity/a1/intervals": (200, {"icu_intervals": []}),
        "/activity/a1/streams": streams,
        "/activity/a1/power-curve": (404, {}),
    }


def test_stream_outage_marks_unit_incomplete(no_sleep):
    api = IntervalsApiService()
    session = _RoutedSession(_activity_routes("net"))
    act = _act("a1", "2026-12-01", moving_time=3600)
    result = api.process_single_activity(session, act, {}, do_deep=True)
    assert result.get(analysis.DEEP_MISSING_FLAG) is True
    assert not export_support.has_full_depth(result)


def test_unit_without_streams_counts_as_complete(no_sleep):
    api = IntervalsApiService()
    session = _RoutedSession(_activity_routes((404, {})))
    act = _act("a1", "2026-12-01", moving_time=3600)
    result = api.process_single_activity(session, act, {}, do_deep=True)
    assert result.get(analysis.DEEP_DONE_FLAG) is True
    assert export_support.has_full_depth(result)


def test_wellness_error_is_kept_for_status(no_sleep):
    api = IntervalsApiService()
    session = _RoutedSession({"/wellness": "net"})
    assert api.fetch_wellness_map(session, "i1", "2026-12-01", "2026-12-07") == {}
    assert api.wellness_error


# =========================================================================
# T4: Drive legt nach einem Suchfehler nichts neu an, merkt sich Datei-IDs
# =========================================================================

class _DriveSession:
    def __init__(self, handler):
        self.handler = handler
        self.calls = []

    def request(self, method, url, headers=None, timeout=None, **kwargs):
        self.calls.append((method, url, kwargs))
        return self.handler(method, url, kwargs)


def _drive(data_dir, handler):
    storage = StorageService(base_dir=str(data_dir))
    gdrive = GDriveSyncService(storage)
    gdrive._save_token({"access_token": "tok", "refresh_token": "ref",
                        "expiry_time": 9_999_999_999})
    gdrive._session = _DriveSession(handler)
    return gdrive


def test_folder_search_failure_creates_nothing(data_dir, monkeypatch):
    import services.gdrive_sync as gs
    monkeypatch.setattr(gs.time, "sleep", lambda _s: None)
    gdrive = _drive(data_dir, lambda m, u, k: _Resp(500, {"error": "backend"}))
    with pytest.raises(GDriveError):
        gdrive.get_or_create_folder("Ordner")
    assert not [c for c in gdrive._session.calls if c[0] == "POST"]


def test_file_search_failure_creates_no_duplicate(data_dir, monkeypatch):
    import services.gdrive_sync as gs
    monkeypatch.setattr(gs.time, "sleep", lambda _s: None)
    gdrive = _drive(data_dir, lambda m, u, k: _Resp(403, {"error": "rateLimit"}))
    with pytest.raises(GDriveError):
        gdrive.upload_or_update_file("a.md", "x", folder_id="F1")
    assert not [c for c in gdrive._session.calls if c[0] == "POST"]


def test_known_file_id_is_patched_directly(data_dir):
    def handler(method, url, kwargs):
        if method == "PATCH" and url.endswith("/FILE1"):
            return _Resp(200, {"id": "FILE1", "trashed": False})
        raise AssertionError(f"unerwartet: {method} {url}")

    gdrive = _drive(data_dir, handler)
    gdrive.storage.set(FILE_IDS_STORAGE_KEY, {"F1/a.md": "FILE1"})
    result = gdrive.upload_or_update_file("a.md", "inhalt", folder_id="F1")
    assert result["id"] == "FILE1"
    assert len(gdrive._session.calls) == 1


def test_new_file_id_is_remembered(data_dir):
    def handler(method, url, kwargs):
        if method == "GET":
            return _Resp(200, {"files": []})
        if method == "POST":
            return _Resp(200, {"id": "NEU1"})
        raise AssertionError(method)

    gdrive = _drive(data_dir, handler)
    gdrive.upload_or_update_file("a.md", "inhalt", folder_id="F1")
    assert gdrive._known_ids()["F1/a.md"] == "NEU1"


def test_trashed_known_file_falls_back_to_search(data_dir):
    def handler(method, url, kwargs):
        if method == "PATCH" and url.endswith("/ALT"):
            return _Resp(200, {"id": "ALT", "trashed": True})
        if method == "GET":
            return _Resp(200, {"files": [{"id": "OK1"}, {"id": "OK2"}]})
        if method == "PATCH" and url.endswith("/OK1"):
            return _Resp(200, {"id": "OK1", "trashed": False})
        raise AssertionError(f"{method} {url}")

    gdrive = _drive(data_dir, handler)
    gdrive.storage.set(FILE_IDS_STORAGE_KEY, {"F1/a.md": "ALT"})
    logs = []
    gdrive.upload_or_update_file("a.md", "inhalt", folder_id="F1", log_cb=logs.append)
    assert gdrive._known_ids()["F1/a.md"] == "OK1"
    assert any("2×" in line for line in logs)


# =========================================================================
# T5: abgelaufene Anmeldung
# =========================================================================

def test_rejected_refresh_token_marks_login_expired(data_dir, monkeypatch):
    storage = StorageService(base_dir=str(data_dir))
    gdrive = GDriveSyncService(storage)
    gdrive.save_credentials("123-abc.apps.googleusercontent.com", "geheim")
    gdrive._save_token({"access_token": "alt", "refresh_token": "ref", "expiry_time": 0})

    def fake_post(url, data=None, timeout=None):
        return _Resp(400, {"error": "invalid_grant", "error_description": "Token has been expired"})

    monkeypatch.setattr(oauth_pkce.requests, "post", fake_post)
    with pytest.raises(GDriveError) as excinfo:
        gdrive._access_token()
    assert "neu verbinden" in str(excinfo.value)
    assert gdrive.is_authenticated() is False
    assert gdrive.is_login_expired() is True
    # Das Token bleibt gespeichert (nur markiert).
    assert gdrive._load_token()["refresh_token"] == "ref"


# =========================================================================
# 1-Klick: Auswahl der Woche, Nachlauf, gelöschte Einheiten
# =========================================================================

def test_recent_window_covers_seven_calendar_days():
    today = date(2026, 12, 13)
    acts = [_act("old", "2026-12-06"), _act("edge", "2026-12-07"), _act("new", "2026-12-13")]
    picked = export_support.select_recent_window(acts, 7, today=today)
    assert [a["id"] for a in picked] == ["new", "edge"]


def test_backfill_selects_missing_and_shallow_units():
    api_acts = [_act("full", "2026-12-01"), _act("shallow", "2026-12-02"),
                _act("missing", "2026-12-03"), _act("week", "2026-12-12")]
    cached = [
        _act("full", "2026-12-01", deep_analysis={"pacing_segments": []}),
        _act("shallow", "2026-12-02", deep_analysis={"power_curve": {"5s": 400}}),
    ]
    picked = export_support.select_backfill_activities(api_acts, cached, exclude_ids={"week"})
    assert [a["id"] for a in picked] == ["missing", "shallow"]


def test_deleted_units_are_removed_only_inside_window():
    cached = [_act("gone_old", "2026-11-01"), _act("gone_new", "2026-12-10"),
              _act("kept", "2026-12-11")]
    kept, removed = export_support.remove_deleted_in_window(
        cached, [_act("kept", "2026-12-11")], "2026-12-07")
    assert removed == 1
    assert [a["id"] for a in kept] == ["gone_old", "kept"]


def test_shallow_update_keeps_existing_full_depth():
    old = _act("a1", "2026-12-01", deep_analysis={"pacing_segments": [1], "power_curve": {"5s": 1}},
               context_factors={"tags": ["heat"]})
    old[analysis.DEEP_DONE_FLAG] = True
    new = _act("a1", "2026-12-01", name="umbenannt", deep_analysis={"power_curve": {"5s": 2}})
    merged = export_support.upsert_cache_activities([old], [new])[0]
    assert merged["name"] == "umbenannt"
    assert merged["deep_analysis"]["pacing_segments"] == [1]
    assert merged["context_factors"] == {"tags": ["heat"]}
    assert export_support.has_full_depth(merged)


# =========================================================================
# 1-Klick-Lauf als Ganzes (ohne Oberfläche, mit Schein-API)
# =========================================================================

class _FakeApi:
    """Liefert Aktivitätenliste und verarbeitete Einheiten mit Zeitreihe."""

    def __init__(self, activities, fail_ids=(), cancel_after=None):
        self.activities = activities
        self.fail_ids = set(fail_ids)
        self.processed = []
        self.wellness_error = None

    def fetch_activities_since(self, session, athlete_id, days_back, log_cb=None):
        return list(self.activities)

    def fetch_wellness_map(self, session, athlete_id, oldest, newest, log_cb=None):
        return {}

    def fetch_power_curve_only(self, session, act_id, log_cb=None):
        return {}

    def process_single_activity(self, session, act, wellness_map, do_deep, context=None,
                                profile=None, log_cb=None):
        assert do_deep is True
        if act["id"] in self.fail_ids:
            raise IntervalsApiError("kaputt", 500)
        self.processed.append(act["id"])
        series = [{"t": i * 30, "w": 200 + i, "hr": 120 + i // 2} for i in range(120)]
        return {
            "id": act["id"], "date": act["start_date_local"], "name": act.get("name", act["id"]),
            "type": "VirtualRide", "sport": "cycling",
            "session_metrics": {"duration_sec": 3600, "norm_power": 230, "avg_power": 220,
                                "training_stress_score": 60, "intensity_factor": 0.78,
                                "trainer": True},
            "deep_analysis": {"power_timeseries": series, "pacing_segments": [],
                              "power_curve": {"5s": 600}},
            analysis.DEEP_DONE_FLAG: True,
        }


def _api_act(act_id, day, hour=8):
    return {"id": act_id, "start_date_local": f"{day}T{hour:02d}:00:00", "type": "VirtualRide",
            "name": f"Einheit {act_id}"}


TODAY = date(2026, 12, 13)


def _run(api, cache, **kw):
    saves = []
    result = export_support.run_one_click(
        api, None, "i1", {"cycling": {"ftp_outdoor": 290}}, cache,
        save_cb=lambda c: saves.append(len(c["activities"])) or True,
        today=TODAY, throttle=0, **kw)
    return result, saves


def test_one_click_week_is_repeatable_and_complete():
    acts = [_api_act("w1", "2026-12-12"), _api_act("w2", "2026-12-08"),
            _api_act("alt", "2026-11-01")]
    cache = {"activities": []}
    first, saves = _run(_FakeApi(acts), cache)
    assert first["quick_count"] == 2
    assert "#### Verlaufsprofil (" in first["quick_md"]
    assert first["backfilled"] == 1 and first["backfill_pending"] == 0
    assert "Detailarchiv" in first["details_md"] and "2026-11-01" in first["details_md"]
    assert saves, "der Cache muss gesichert werden"

    api2 = _FakeApi(acts)
    second, _ = _run(api2, cache)
    assert second["quick_count"] == 2
    assert sorted(api2.processed) == ["w1", "w2"], "Nachlauf darf nichts doppelt holen"
    strip = lambda t: t.split("\n", 2)[2]
    assert strip(second["quick_md"]) == strip(first["quick_md"])
    # Im Cache liegen gekürzte Kopien mit verdichtetem Profil.
    cached = {a["id"]: a for a in cache["activities"]}
    assert "power_timeseries" not in cached["w1"]["deep_analysis"]
    assert cached["w1"]["deep_analysis"][analysis.SERIES_PROFILE_KEY]


def test_one_click_without_units_keeps_quick_but_builds_history():
    cache = {"activities": []}
    result, _ = _run(_FakeApi([_api_act("alt", "2026-10-01")]), cache)
    assert result["quick_md"] is None
    assert result["history_md"] and result["details_md"]


def test_one_click_cancel_in_backfill_resumes_next_time():
    acts = [_api_act("w1", "2026-12-12")] + [_api_act(f"b{i}", f"2026-11-{10 + i:02d}")
                                            for i in range(5)]
    cache = {"activities": []}
    api = _FakeApi(acts)
    calls = {"n": 0}

    def cancel_after_three():
        calls["n"] += 1
        return len(api.processed) >= 3

    first, _ = _run(api, cache, should_cancel=cancel_after_three)
    assert first["quick_count"] == 1, "die Woche ist vor dem Abbruch fertig"
    assert first["cancelled"] is True
    api2 = _FakeApi(acts)
    second, _ = _run(api2, cache)
    assert second["backfill_pending"] == 0
    assert "w1" in api2.processed and len(api2.processed) == 1 + (5 - 2)


def test_one_click_stream_failure_counts_and_retries():
    acts = [_api_act("w1", "2026-12-12"), _api_act("w2", "2026-12-11")]
    cache = {"activities": []}
    result, _ = _run(_FakeApi(acts, fail_ids={"w2"}), cache)
    assert result["skipped"] == 1 and result["quick_count"] == 1


def test_one_click_flags_possible_duplicates():
    acts = [_api_act("a", "2026-12-12", 8), dict(_api_act("b", "2026-12-12", 8),
                                                 start_date_local="2026-12-12T08:03:00")]
    result, _ = _run(_FakeApi(acts), {"activities": []})
    assert len(result["duplicates"]) == 1


def test_detail_window_and_weeks_setting():
    cached = [_act("a", "2026-12-13"), _act("b", "2026-09-21"), _act("c", "2026-09-20")]
    picked = export_support.select_detail_window(cached, 12, today=TODAY)
    assert [a["id"] for a in picked] == ["a", "b"]
    assert export_support.normalize_detail_weeks("16") == 16
    assert export_support.normalize_detail_weeks("7") == export_support.DETAIL_WEEKS_DEFAULT


def test_detail_markdown_marks_units_without_depth():
    shallow = {"id": "x", "date": "2026-12-01T08:00:00", "sport": "cycling", "name": "Rolle",
               "session_metrics": {"duration_sec": 3600}, "deep_analysis": {"power_curve": {}}}
    md = analysis.build_detail_markdown([shallow], {}, {})
    assert "## 2026-12-01 · " in md
    assert "noch keine Sekundenauswertung" in md


# =========================================================================
# Oberfläche: Spezialexport-Eingaben, Einstellungen beim Reiterwechsel (T7)
# =========================================================================

def test_special_range_parser():
    from ui.history_view import parse_special_range
    assert parse_special_range("2026-09-01", "2026-09-30", today=TODAY) == ("2026-09-01", "2026-09-30")
    assert parse_special_range("2026-12-01", "2027-01-31", today=TODAY)[1] == "2026-12-13"
    with pytest.raises(ValueError):
        parse_special_range("01.09.2026", "2026-09-30", today=TODAY)
    with pytest.raises(ValueError):
        parse_special_range("2026-10-01", "2026-09-30", today=TODAY)


def test_settings_refresh_keeps_unsaved_input(data_dir):
    from test_mobile_app import MockPage
    from ui.settings_view import SettingsView
    from ui.task_runner import TaskRunner

    storage = StorageService(base_dir=str(data_dir))
    storage.save_all({"api_key": "gespeichert", "detail_weeks": "16"})
    sv = SettingsView(MockPage(), storage, IntervalsApiService(), GDriveSyncService(storage),
                      lambda *a, **kw: None, TaskRunner())
    sv.refresh()
    assert sv.api_key_field.value == "gespeichert"
    assert sv.detail_weeks_dropdown.value == "16"

    sv.api_key_field.value = "neu getippt"
    storage.set("athlete_id", "i7")          # z. B. vom Quick-Export geschrieben
    sv.refresh()                              # Reiterwechsel
    assert sv.api_key_field.value == "neu getippt"

    sv.on_save_clicked(None)
    assert storage.get("api_key") == "neu getippt"
    storage.save_all({"api_key": "von woanders"})
    sv.refresh()
    assert sv.api_key_field.value == "von woanders"
