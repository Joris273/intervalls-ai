"""Tests für die Android-App: Services, Storage, Netzwerk-Fehlerbilder und UI-Aufbau."""
import json
import os
import sys

import pytest
import requests

APP_DIR = os.path.dirname(os.path.abspath(__file__))
PARENT_DIR = os.path.abspath(os.path.join(APP_DIR, ".."))
for _path in (APP_DIR, PARENT_DIR):
    if _path not in sys.path:
        sys.path.insert(0, _path)

import app_paths
import secure_store
from config import DEFAULT_CONFIG, APP_NAME, GDRIVE_DEFAULT_FOLDER_NAME
from services.storage_service import StorageService
from services.intervals_api import (IntervalsApiService, IntervalsApiError, build_profile,
                                    friendly_error, parse_pace_to_speed)
from services.gdrive_sync import GDriveSyncService, GDriveError, escape_query_value
from ui.task_runner import TaskRunner
from ui import export_helpers
import intervals_analysis as analysis


@pytest.fixture
def isolated_data_dir(tmp_path, monkeypatch):
    """Lenkt das App-Datenverzeichnis auf einen temporären Pfad um.

    Ohne das würden Tests in das echte Benutzerdatenverzeichnis schreiben.
    """
    monkeypatch.setenv("FLET_APP_STORAGE_DATA", str(tmp_path))
    return tmp_path


# =========================================================================
# Konfiguration
# =========================================================================

def test_config_defaults():
    assert APP_NAME == "Intervals.icu AI Export"
    assert DEFAULT_CONFIG["gdrive_folder_name"] == GDRIVE_DEFAULT_FOLDER_NAME
    # Gewicht, FTP und Lauf-Schwellen kommen aus Intervals.icu, nicht aus der Konfiguration.
    for removed in ("ftp", "weight", "run_ftp", "run_threshold_pace"):
        assert removed not in DEFAULT_CONFIG
    # Rückfallwerte ohne erfundenen Standard
    assert DEFAULT_CONFIG["max_hr"] == DEFAULT_CONFIG["age"] == DEFAULT_CONFIG["vo2max"] == ""


def test_no_credentials_are_shipped():
    """Die App darf keine OAuth-Zugangsdaten mitliefern.

    Ein in die APK kompiliertes Secret ist trivial auslesbar; ein früher hier
    hinterlegtes Google-Client-Secret war dadurch öffentlich.
    """
    import config
    source = open(config.__file__, encoding="utf-8").read()
    assert "GOCSPX" not in source, "Google-Client-Secret in config.py gefunden"
    assert not hasattr(config, "GDRIVE_CLIENT_SECRET")
    assert not hasattr(config, "GDRIVE_CLIENT_ID")


# =========================================================================
# Speicher
# =========================================================================

def test_storage_service(tmp_path):
    storage = StorageService(base_dir=str(tmp_path))
    assert storage.get("quick_count") == "5"

    storage.set("vo2max", "61")
    assert storage.get("vo2max") == "61"

    assert storage.load_cache() == {"activities": []}
    storage.save_cache({"activities": [{"id": "i123", "name": "Test Ride"}]})
    loaded = storage.load_cache()
    assert len(loaded["activities"]) == 1

    assert storage.clear_cache() is True
    assert storage.load_cache() == {"activities": []}


def test_storage_fernet_encryption(tmp_path):
    storage = StorageService(base_dir=str(tmp_path))
    secret_api_key = "super_secret_api_key_12345"
    storage.set("api_key", secret_api_key)

    secure_file = os.path.join(str(tmp_path), "intervals_config_secure.bin")
    assert os.path.exists(secure_file)

    with open(secure_file, "rb") as f:
        raw_content = f.read()
    assert secret_api_key.encode("utf-8") not in raw_content

    storage2 = StorageService(base_dir=str(tmp_path))
    assert storage2.get("api_key") == secret_api_key


def test_storage_key_is_random_per_installation(tmp_path):
    """Der Schlüssel darf nicht mehr aus Hardware-Merkmalen abgeleitet werden.

    Zuvor ergab sich der Schlüssel aus platform.node()/processor()/machine(). Auf
    Android sind diese Werte praktisch konstant — der Schlüssel war damit über alle
    Geräte hinweg vorhersagbar.
    """
    key_a = secure_store.load_or_create_key(str(tmp_path / "a"))
    key_b = secure_store.load_or_create_key(str(tmp_path / "b"))
    assert key_a != key_b
    assert key_a not in secure_store.legacy_keys()

    # Derselbe Ordner liefert stabil denselben Schlüssel.
    assert secure_store.load_or_create_key(str(tmp_path / "a")) == key_a


def test_storage_migrates_legacy_encrypted_config(tmp_path):
    """Bestandsdaten mit altem, abgeleitetem Schlüssel bleiben lesbar."""
    from cryptography.fernet import Fernet

    legacy_key = secure_store.legacy_keys()[0]
    payload = json.dumps({"api_key": "alter_schluessel_wert", "ftp": "301"}).encode("utf-8")
    config_file = tmp_path / "intervals_config_secure.bin"
    config_file.write_bytes(Fernet(legacy_key).encrypt(payload))

    storage = StorageService(base_dir=str(tmp_path))
    assert storage.get("api_key") == "alter_schluessel_wert"
    assert storage.get("ftp") == "301"

    # Danach mit dem neuen Installationsschlüssel neu geschrieben.
    rewritten = config_file.read_bytes()
    plain, needs_rewrite = secure_store.decrypt_with_migration(
        rewritten, secure_store.load_or_create_key(str(tmp_path)))
    assert needs_rewrite is False
    assert json.loads(plain)["ftp"] == "301"


def test_storage_reports_errors_instead_of_swallowing(tmp_path):
    """Schreibfehler müssen gemeldet werden, statt still zu verschwinden."""
    reported = []
    storage = StorageService(base_dir=str(tmp_path), on_error=reported.append)

    # Ein Verzeichnis anstelle der Cache-Datei erzwingt einen Schreibfehler.
    os.remove(storage.local_cache_file) if os.path.exists(storage.local_cache_file) else None
    os.makedirs(storage.local_cache_file, exist_ok=True)

    assert storage.save_cache({"activities": []}) is False
    assert reported, "Schreibfehler wurde nicht gemeldet"


def test_app_data_dir_uses_flet_storage(isolated_data_dir):
    assert os.path.abspath(app_paths.app_data_dir()) == os.path.abspath(str(isolated_data_dir))
    assert os.path.isdir(app_paths.exports_dir())


def test_migrate_legacy_file_moves_once(tmp_path):
    legacy_dir = tmp_path / "alt"
    target_dir = tmp_path / "neu"
    legacy_dir.mkdir()
    target_dir.mkdir()
    (legacy_dir / "daten.json").write_text("alt", encoding="utf-8")

    result = app_paths.migrate_legacy_file("daten.json", [str(legacy_dir)], target_dir=str(target_dir))
    assert os.path.exists(result)
    assert not (legacy_dir / "daten.json").exists()

    # Eine bereits vorhandene Zieldatei wird nicht überschrieben.
    (legacy_dir / "daten.json").write_text("nochmal alt", encoding="utf-8")
    app_paths.migrate_legacy_file("daten.json", [str(legacy_dir)], target_dir=str(target_dir))
    assert (target_dir / "daten.json").read_text(encoding="utf-8") == "alt"


# =========================================================================
# Netzwerk-Fehlerbilder
# =========================================================================

@pytest.mark.parametrize("error,expected_fragment", [
    (requests.exceptions.ConnectionError(), "Keine Internetverbindung"),
    (requests.exceptions.Timeout(), "Zeitüberschreitung"),
    (IntervalsApiError("API-Key ungültig.", 401), "API-Key ungültig"),
])
def test_friendly_error_messages(error, expected_fragment):
    """Rohe urllib3-Meldungen sind für Endnutzer unbrauchbar."""
    assert expected_fragment in friendly_error(error)


def test_fetch_with_retry_raises_instead_of_returning_none():
    """Erschöpfte Versuche müssen eine Ausnahme werfen, nicht None liefern.

    Ein stilles None führte bei den Aufrufern zu TypeErrors an ganz anderer Stelle.
    """
    api = IntervalsApiService()

    class FailingSession:
        def get(self, *args, **kwargs):
            raise requests.exceptions.ConnectionError()

    with pytest.raises(IntervalsApiError):
        api.fetch_with_retry(FailingSession(), "https://example.invalid", max_retries=1)


def test_session_is_reused_per_api_key():
    api = IntervalsApiService()
    first = api.create_session("key-1")
    assert api.create_session("key-1") is first
    assert api.create_session("key-2") is not first


# =========================================================================
# Profil
# =========================================================================

def test_parse_pace_to_speed():
    assert parse_pace_to_speed("4:00") == pytest.approx(1000 / 240)
    assert parse_pace_to_speed("240") == pytest.approx(1000 / 240)
    assert parse_pace_to_speed("") is None
    assert parse_pace_to_speed("Unsinn") is None


# Aufbau wie die Antwort von /athlete/0 (Stand 30.09.2026), Werte erfunden.
ATHLETE_JSON = {
    "id": "i000001", "icu_weight": 72.4, "weight": None,
    "icu_date_of_birth": "1990-06-15", "icu_resting_hr": 42,
    "sportSettings": [
        {"types": ["Ride", "VirtualRide", "MountainBikeRide", "GravelRide"],
         "ftp": 295, "indoor_ftp": 285, "w_prime": 18500, "p_max": 970,
         "lthr": 146, "max_hr": 161, "threshold_pace": None},
        {"types": ["Run", "VirtualRun", "TrailRun"], "ftp": 370, "indoor_ftp": None,
         "lthr": 150, "max_hr": 161, "threshold_pace": 3.9215686},
        {"types": ["Swim"], "ftp": None, "lthr": 146, "max_hr": 161, "threshold_pace": 0.83},
    ],
}


def test_parse_athlete_settings_reads_both_ftp_values():
    from services.intervals_api import parse_athlete_settings
    parsed = parse_athlete_settings(ATHLETE_JSON)
    cyc = parsed["thresholds"]["cycling"]
    assert (cyc["ftp_outdoor"], cyc["ftp_indoor"], cyc["ftp"]) == (295, 285, 295)
    assert (cyc["w_prime"], cyc["p_max"], cyc["max_hr"]) == (18500, 970, 161)
    run = parsed["thresholds"]["running"]
    assert run["ftp"] == 370 and run["threshold_speed"] == pytest.approx(3.92, abs=0.01)
    assert parsed["athlete"]["weight_kg"] == 72.4
    assert parsed["athlete"]["resting_hr"] == 42


def test_parse_athlete_settings_indoor_only_when_set():
    """W19: Ohne eigene Indoor-FTP erscheint keine „FTP drinnen“; gerechnet wird
    für Rolleneinheiten trotzdem mit der Outdoor-FTP (activity_ftp fällt zurück)."""
    from services.intervals_api import parse_athlete_settings
    data = {"sportSettings": [{"types": ["Ride"], "ftp": 250, "indoor_ftp": None}]}
    cyc = parse_athlete_settings(data)["thresholds"]["cycling"]
    assert cyc["ftp_indoor"] is None
    assert cyc["ftp"] == 250
    profile = {"cycling": {"ftp_outdoor": 250, "ftp_indoor": None}}
    assert analysis.activity_ftp({"type": "VirtualRide"}, profile) == 250


def test_age_from_birthdate():
    from datetime import date
    from services.intervals_api import age_from_birthdate
    assert age_from_birthdate("1990-06-15", date(2026, 9, 30)) == 36
    assert age_from_birthdate("1990-10-01", date(2026, 9, 30)) == 35
    assert age_from_birthdate(None) is None


def test_build_profile_takes_everything_from_intervals():
    """Seit v1.4 stammen Gewicht, beide FTP, VO2max, Max HR und Alter aus der API.

    Eingetragene Altwerte (FTP 285, Gewicht 69, VO2max 63) dürfen nichts überstimmen.
    """
    from services.intervals_api import parse_athlete_settings
    parsed = parse_athlete_settings(ATHLETE_JSON)
    body = {"weight_kg": 72.4, "weight_date": "2026-09-30", "vo2max": 68.0}
    conf = {"ftp": "285", "weight": "69", "vo2max": "63", "max_hr": "170", "age": "30",
            "run_threshold_pace": "5:00"}
    profile = build_profile(conf, parsed["thresholds"], body, parsed["athlete"])

    cyc, run = profile["cycling"], profile["running"]
    assert (cyc["ftp_outdoor"], cyc["ftp_indoor"]) == (295, 285)
    assert cyc["weight_kg"] == run["weight_kg"] == 72.4
    assert cyc["vo2max"] == 68.0 and cyc["max_hr"] == 161
    assert run["threshold_pace_sec_per_km"] == 255      # 4:15/km aus der API, nicht 5:00
    assert profile["sources"]["weight"] == "Intervals.icu Wellness"
    assert profile["sources"]["vo2max"] == "Intervals.icu Wellness"
    assert profile["body"]["weight_date"] == "2026-09-30"


def test_build_profile_weight_falls_back_to_athlete_profile():
    profile = build_profile({}, {}, {}, {"weight_kg": 70.2})
    assert profile["cycling"]["weight_kg"] == 70.2
    assert profile["sources"]["weight"] == "Intervals.icu"


def test_build_profile_uses_manual_values_only_as_fallback():
    profile = build_profile({"vo2max": "63", "max_hr": "170", "age": "42"}, {}, {}, {})
    assert profile["cycling"]["vo2max"] == 63.0
    assert profile["cycling"]["max_hr"] == 170
    assert profile["sources"]["vo2max"] == "Profileintrag"


def test_build_profile_falls_back_to_api_thresholds():
    profile = build_profile({}, {"running": {"threshold_speed": 3.5, "ftp": 290, "lthr": 170}})
    assert profile["running"]["threshold_speed"] == 3.5
    assert profile["running"]["run_ftp"] == 290
    assert profile["running"]["lthr"] == 170


def test_build_profile_invents_no_values():
    """Ohne API-Werte und Einträge bleibt alles leer — früher standen hier 250 W / 75 kg."""
    profile = build_profile({"ftp": "", "weight": "abc", "max_hr": None})
    assert profile["cycling"]["ftp"] is None
    assert profile["cycling"]["weight_kg"] is None
    assert profile["cycling"]["max_hr"] is None


# =========================================================================
# Google Drive
# =========================================================================

def test_escape_query_value_handles_apostrophe():
    """Ein Apostroph im Ordnernamen hat die Drive-Abfrage zuvor zerbrochen."""
    assert escape_query_value("Jan's Ordner") == "Jan\\'s Ordner"
    assert escape_query_value("Pfad\\mit\\Backslash") == "Pfad\\\\mit\\\\Backslash"


def test_gdrive_requires_user_credentials(tmp_path):
    storage = StorageService(base_dir=str(tmp_path))
    sync = GDriveSyncService(storage_service=storage)

    assert sync.has_credentials() is False
    with pytest.raises(GDriveError):
        sync.begin_auth()


VALID_ID = "123456789012-abc.apps.googleusercontent.com"
VALID_SECRET = "GOCSPX-beispielwert"


def test_gdrive_credentials_from_json_file(tmp_path):
    """Der vorgesehene Weg: die heruntergeladene client_secrets.json einlesen."""
    storage = StorageService(base_dir=str(tmp_path))
    sync = GDriveSyncService(storage_service=storage)

    content = json.dumps({"installed": {
        "client_id": VALID_ID, "client_secret": VALID_SECRET,
        "project_id": "irgendwas", "redirect_uris": ["http://localhost"]}})
    sync.save_credentials(content)

    assert sync.has_credentials() is True
    assert sync.get_credentials() == (VALID_ID, VALID_SECRET)


def test_gdrive_credentials_from_two_fields(tmp_path):
    """Rückfallweg: beide Werte einzeln eintragen."""
    storage = StorageService(base_dir=str(tmp_path))
    sync = GDriveSyncService(storage_service=storage)

    sync.save_credentials(VALID_ID, VALID_SECRET)
    assert sync.get_credentials() == (VALID_ID, VALID_SECRET)


def test_gdrive_credentials_tolerate_whitespace(tmp_path):
    """Beim Kopieren aus der Cloud Console rutschen leicht Leerzeichen mit."""
    storage = StorageService(base_dir=str(tmp_path))
    sync = GDriveSyncService(storage_service=storage)

    sync.save_credentials(f"  {VALID_ID}  ", f"\n{VALID_SECRET}\t")
    assert sync.get_credentials() == (VALID_ID, VALID_SECRET)


@pytest.mark.parametrize("client_id,secret,fragment", [
    ("", None, "Client-ID"),
    ("irgendwas", "GOCSPX-x", "googleusercontent.com"),
    (VALID_ID, "", "Client-Secret"),
    ('{"installed": {}}', None, "Client-ID"),
    ("{kaputt", None, "keines"),
])
def test_gdrive_rejects_invalid_credentials(tmp_path, client_id, secret, fragment):
    """Fehlermeldungen müssen sagen, was konkret fehlt."""
    storage = StorageService(base_dir=str(tmp_path))
    sync = GDriveSyncService(storage_service=storage)

    with pytest.raises(GDriveError) as excinfo:
        sync.save_credentials(client_id, secret)
    assert fragment in str(excinfo.value)
    assert sync.has_credentials() is False


def test_token_exchange_retries_on_network_error(monkeypatch):
    """Ein einzelner Netzfehler darf die Anmeldung nicht scheitern lassen.

    Der Token-Tausch faellt zeitlich mit dem Wechsel Browser -> App zusammen. In
    genau diesem Moment schlaegt die Namensaufloesung auf Android fehl
    ("Failed to resolve 'oauth2.googleapis.com'"), obwohl im Browser alles lief.
    """
    from services import oauth_pkce

    calls = {"n": 0}

    class Ok:
        status_code = 200

        @staticmethod
        def json():
            return {"access_token": "tok", "expires_in": 3600}

    def flaky_post(url, data=None, timeout=None):
        calls["n"] += 1
        if calls["n"] < 3:
            raise requests.exceptions.ConnectionError("Failed to resolve")
        return Ok()

    monkeypatch.setattr(oauth_pkce.requests, "post", flaky_post)
    monkeypatch.setattr(oauth_pkce, "TOKEN_RETRY_DELAY_SECONDS", 0)

    assert oauth_pkce._post_token({"code": "x"})["access_token"] == "tok"
    assert calls["n"] == 3


def test_token_exchange_gives_up_with_helpful_message(monkeypatch):
    from services import oauth_pkce

    def always_fails(url, data=None, timeout=None):
        raise requests.exceptions.ConnectionError("Failed to resolve")

    monkeypatch.setattr(oauth_pkce.requests, "post", always_fails)
    monkeypatch.setattr(oauth_pkce, "TOKEN_RETRY_DELAY_SECONDS", 0)
    monkeypatch.setattr(oauth_pkce, "TOKEN_RETRY_ATTEMPTS", 2)

    with pytest.raises(RuntimeError) as excinfo:
        oauth_pkce._post_token({"code": "x"})
    assert "im Vordergrund" in str(excinfo.value)


def test_token_exchange_does_not_retry_rejections(monkeypatch):
    """Lehnt Google inhaltlich ab, ist Wiederholen sinnlos — und verschleiert nur."""
    from services import oauth_pkce

    calls = {"n": 0}

    class Rejected:
        status_code = 400

        @staticmethod
        def json():
            return {"error": "invalid_grant", "error_description": "Code was already redeemed"}

    def rejecting_post(url, data=None, timeout=None):
        calls["n"] += 1
        return Rejected()

    monkeypatch.setattr(oauth_pkce.requests, "post", rejecting_post)
    monkeypatch.setattr(oauth_pkce, "TOKEN_RETRY_DELAY_SECONDS", 0)

    with pytest.raises(RuntimeError) as excinfo:
        oauth_pkce._post_token({"code": "x"})

    assert calls["n"] == 1, "Eine inhaltliche Ablehnung wurde wiederholt"
    assert "abgelaufen" in str(excinfo.value) or "verwendet" in str(excinfo.value)


@pytest.mark.parametrize("code,fragment", [
    ("invalid_client", "Client-ID oder Client-Secret"),
    ("redirect_uri_mismatch", "Desktop-App"),
    ("irgendwas_neues", "irgendwas_neues"),
])
def test_token_error_messages_are_actionable(code, fragment):
    """Fehlermeldungen muessen sagen, was zu tun ist — nicht nur, was kaputt ist."""
    from services import oauth_pkce

    class Resp:
        status_code = 400

        @staticmethod
        def json():
            return {"error": code, "error_description": "..."}

    assert fragment in oauth_pkce._describe_token_error(Resp())


def test_gdrive_credentials_survive_restart(tmp_path):
    storage = StorageService(base_dir=str(tmp_path))
    GDriveSyncService(storage_service=storage).save_credentials(VALID_ID, VALID_SECRET)

    reread = GDriveSyncService(storage_service=StorageService(base_dir=str(tmp_path)))
    assert reread.get_credentials() == (VALID_ID, VALID_SECRET)


# =========================================================================
# Task-Runner
# =========================================================================

def test_task_runner_allows_only_one_task():
    """Zwei Views dürfen nicht gleichzeitig in dieselbe Cache-Datei schreiben."""
    runner = TaskRunner()
    assert runner.try_begin("quick_master") is True
    assert runner.try_begin("history_bulk") is False
    runner.end()
    assert runner.try_begin("history_bulk") is True


def test_task_runner_cancel_and_listeners():
    runner = TaskRunner()
    events = []
    runner.add_listener(lambda r: events.append(r.owner))

    runner.try_begin("quick_export")
    assert runner.cancel_requested is False
    runner.request_cancel()
    assert runner.cancel_requested is True

    runner.end()
    assert runner.cancel_requested is False
    assert events, "Listener wurden nicht benachrichtigt"


def test_task_runner_survives_broken_listener():
    runner = TaskRunner()

    def broken(_):
        raise RuntimeError("kaputt")

    runner.add_listener(broken)
    assert runner.try_begin("quick_fetch") is True  # darf nicht durchschlagen


# =========================================================================
# Export-Helfer
# =========================================================================

def test_strip_timeseries_removes_large_arrays():
    """Die Zeitreihen sind der größte Speicherposten im Historien-Cache."""
    activity = {
        "id": "1",
        "deep_analysis": {"power_timeseries": [1] * 500, "pace_timeseries": [2] * 500,
                          "power_curve": {"5s": 900}},
    }
    result = export_helpers.strip_timeseries(activity)

    assert "power_timeseries" not in result["deep_analysis"]
    assert "pace_timeseries" not in result["deep_analysis"]
    assert result["deep_analysis"]["power_curve"] == {"5s": 900}
    # Das Original bleibt unangetastet.
    assert "power_timeseries" in activity["deep_analysis"]


def test_write_export_files(isolated_data_dir):
    target = export_helpers.write_export_files([("bericht.md", "# Titel"), ("daten.json", "{}")])
    assert open(os.path.join(target, "bericht.md"), encoding="utf-8").read() == "# Titel"
    assert not [f for f in os.listdir(target) if f.endswith(".tmp")]


def test_sync_to_drive_skipped_when_disabled():
    uploaded, errors = export_helpers.sync_to_drive(None, {"gdrive_auto_sync": False}, [])
    assert uploaded == [] and errors == []


def test_sync_to_drive_reports_errors_without_raising():
    """Ein fehlgeschlagener Upload darf den fertigen Export nicht kippen."""
    class BrokenDrive:
        def is_authenticated(self):
            return True

        def sync_files(self, *args, **kwargs):
            raise RuntimeError("Drive weg")

    uploaded, errors = export_helpers.sync_to_drive(
        BrokenDrive(), {"gdrive_auto_sync": True}, [("a.md", "x", "text/markdown")])
    assert uploaded == []
    assert errors and "Drive weg" in errors[0]


# =========================================================================
# Integration & UI
# =========================================================================

def test_process_activity_integration():
    api = IntervalsApiService()
    act = {
        "id": "12345",
        "name": "Morning Ride",
        "type": "Ride",
        "start_date_local": "2026-08-20T08:00:00",
        "moving_time": 3600,
        "icu_average_watts": 200,
    }
    wellness_map = {"2026-08-20": {"hrv": 65, "restingHR": 48, "sleepSecs": 28800, "sleepScore": 85}}
    profile = build_profile({"ftp": "250", "weight": "75"})

    api.fetch_with_retry = lambda session, url, params=None, max_retries=4, log_cb=None: {}

    processed = api.process_single_activity(
        session=object(), act=act, wellness_map=wellness_map, do_deep=False,
        context={"tags": ["alcohol_previous_evening"], "note": "Feier am Vorabend"},
        profile=profile,
    )

    assert processed["id"] == "12345"
    assert processed.get("recovery_context", {}).get("hrv") == 65
    assert processed.get("context_factors", {}).get("tags") == ["alcohol_previous_evening"]

    md_text = analysis.build_quick_markdown([processed], profile, wellness_map)
    assert "Morning Ride" in md_text


class MockClientStorage:
    def __init__(self):
        self._data = {}

    def get(self, key):
        return self._data.get(key)

    def set(self, key, value):
        self._data[key] = value


class MockWindow:
    def __init__(self):
        self.width = self.height = self.min_width = self.min_height = 0


class MockPage:
    """Bildet die von main() genutzte Flet-Page-Oberfläche nach.

    Enthält bewusst show_dialog/pop_dialog: Genau über diese API laufen Dialoge seit
    Flet 0.70. Die App hatte sie zuvor an page.overlay vorbeigereicht.
    """

    def __init__(self):
        self.title = ""
        self.theme_mode = None
        self.padding = None
        self.bgcolor = None
        self.platform = None
        self.window = MockWindow()
        self.client_storage = None
        self.navigation_bar = None
        self.appbar = None
        self.controls = []
        self.services = []
        self.overlay = []
        self.shown_dialogs = []

    def add(self, control):
        self.controls.append(control)

    def update(self):
        pass

    def show_dialog(self, dialog):
        self.shown_dialogs.append(dialog)

    def pop_dialog(self):
        return self.shown_dialogs.pop() if self.shown_dialogs else None

    def run_thread(self, fn):
        fn()

    def set_clipboard(self, value):
        self.clipboard = value


def test_dialogs_use_dialog_api_not_overlay():
    """Dialoge müssen über show_dialog laufen, nicht über page.overlay."""
    from ui import dialogs

    page = MockPage()
    dialogs.toast(page, "Hallo")

    assert len(page.shown_dialogs) == 1
    assert page.overlay == [], "Dialog landete im Overlay statt im Dialog-Stack"

    dialogs.dismiss(page)
    assert page.shown_dialogs == []


def test_dialogs_fall_back_to_overlay_on_old_flet():
    """Auf älteren Flet-Versionen bleibt der Overlay-Weg als Rückfallebene."""
    from ui import dialogs

    class OldPage:
        def __init__(self):
            self.overlay = []

        def update(self):
            pass

    page = OldPage()
    dialog = type("D", (), {"open": False})()
    dialogs.show(page, dialog)

    assert dialog in page.overlay
    assert dialog.open is True


def test_main_page_initialization(isolated_data_dir):
    from main import main

    page = MockPage()
    main(page)

    assert len(page.controls) == 1
    assert page.navigation_bar is not None
    assert page.appbar is not None
    assert page.theme_mode is not None


def test_ui_views_import():
    from ui.quick_view import QuickView
    from ui.history_view import HistoryView
    from ui.settings_view import SettingsView
    from ui.context_sheet import show_context_bottom_sheet

    assert all([QuickView, HistoryView, SettingsView, show_context_bottom_sheet])


def test_quick_view_has_no_clipboard_button(isolated_data_dir):
    """Die Zwischenablage-Option wurde entfernt; der Export läuft über share_btn."""
    from ui.quick_view import QuickView

    page = MockPage()
    storage = StorageService(base_dir=str(isolated_data_dir))
    runner = TaskRunner()
    qv = QuickView(page, storage, None, None, lambda *a, **kw: None, runner)

    assert not hasattr(qv, "copy_btn"), "copy_btn sollte nicht mehr existieren"
    assert not hasattr(qv, "on_copy_clicked"), "on_copy_clicked sollte nicht mehr existieren"
    assert hasattr(qv, "share_btn"), "share_btn muss weiterhin vorhanden sein"


def test_ui_sources_contain_no_set_clipboard():
    """Keine UI-Datei darf das in Flet veraltete set_clipboard aufrufen."""
    ui_folder = os.path.join(APP_DIR, "ui")
    for fname in os.listdir(ui_folder):
        if fname.endswith(".py"):
            content = open(os.path.join(ui_folder, fname), encoding="utf-8").read()
            assert "set_clipboard" not in content, f"{fname} enthält noch 'set_clipboard'"


# =========================================================================
# Wiederholungen: nur, was sich beim nächsten Versuch ändern kann
# =========================================================================
#
# Hier lag ein teurer Fehler: `raise_for_status()` machte aus einem 404 einen
# HTTPError, der als vorübergehender Netzwerkfehler galt und viermal mit je zwei
# Sekunden Pause wiederholt wurde. Neun Einheiten ohne Leistungsmesser kosteten
# so bei JEDEM Historien-Abruf rund 54 Sekunden — ohne je zu einem anderen
# Ergebnis zu führen.


class _FakeResponse:
    """Minimale Antwort mit Statuscode — mehr braucht fetch_with_retry nicht."""

    def __init__(self, status_code, payload=None):
        self.status_code = status_code
        self._payload = {} if payload is None else payload
        self.headers = {}

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.exceptions.HTTPError(response=self)


class _CountingSession:
    """Zählt, wie oft tatsächlich angefragt wurde."""

    def __init__(self, status_code):
        self.status_code = status_code
        self.calls = 0

    def get(self, *args, **kwargs):
        self.calls += 1
        return _FakeResponse(self.status_code)


@pytest.mark.parametrize("status", [400, 401, 403, 404, 422])
def test_client_errors_are_answered_once(status):
    """Ein 4xx ist eine endgültige Antwort — Wiederholen kostet nur Zeit."""
    api = IntervalsApiService()
    session = _CountingSession(status)

    with pytest.raises(IntervalsApiError):
        api.fetch_with_retry(session, "https://example.invalid", max_retries=4)

    assert session.calls == 1, f"HTTP {status} wurde {session.calls}x angefragt"


@pytest.mark.parametrize("status", [500, 502, 503])
def test_server_errors_are_retried(status, monkeypatch):
    """Ein Serverfehler kann beim nächsten Versuch verschwunden sein."""
    from services import intervals_api as api_module
    monkeypatch.setattr(api_module.time, "sleep", lambda _s: None)

    api = IntervalsApiService()
    session = _CountingSession(status)

    with pytest.raises(IntervalsApiError):
        api.fetch_with_retry(session, "https://example.invalid", max_retries=4)

    assert session.calls == 4, f"HTTP {status} wurde nur {session.calls}x versucht"


def test_rate_limit_is_still_retried(monkeypatch):
    """429 bleibt wiederholenswert — sonst bricht ein langer Abruf grundlos ab."""
    from services import intervals_api as api_module
    monkeypatch.setattr(api_module.time, "sleep", lambda _s: None)

    api = IntervalsApiService()
    session = _CountingSession(429)

    with pytest.raises(IntervalsApiError):
        api.fetch_with_retry(session, "https://example.invalid", max_retries=3)

    assert session.calls == 3


# =========================================================================
# Trainingsplan
# =========================================================================

class _RecordingSession:
    """Merkt sich die Anfrage und liefert eine feste Antwort."""

    def __init__(self, payload, status_code=200):
        self.payload = payload
        self.status_code = status_code
        self.requests = []

    def get(self, url, params=None, timeout=None):
        self.requests.append((url, params))
        return _FakeResponse(self.status_code, self.payload)


def test_config_has_plan_defaults():
    from config import PLAN_MD_DATA_FILE_NAME
    assert PLAN_MD_DATA_FILE_NAME == "gemini_training_plan.md"
    assert export_helpers.normalize_plan_days(DEFAULT_CONFIG["plan_days_ahead"]) == 14


def test_fetch_planned_events_requests_the_calendar():
    api = IntervalsApiService()
    session = _RecordingSession([{"id": 1, "category": "WORKOUT"}])

    events = api.fetch_planned_events(session, "i42", "2026-09-29", "2026-10-12")

    assert events == [{"id": 1, "category": "WORKOUT"}]
    url, params = session.requests[0]
    assert url.endswith("/athlete/i42/events")
    assert params["oldest"] == "2026-09-29" and params["newest"] == "2026-10-12"
    assert params["resolve"] == "true"


def test_fetch_planned_events_tolerates_unexpected_payload():
    api = IntervalsApiService()
    assert api.fetch_planned_events(_RecordingSession({"error": "?"}), "i42", "a", "b") == []


def test_fetch_planned_events_raises_on_client_errors():
    api = IntervalsApiService()
    with pytest.raises(IntervalsApiError):
        api.fetch_planned_events(_RecordingSession([], status_code=403), "i42", "a", "b")


class _PlanApi:
    def __init__(self, events=None, error=None):
        self.events = events or []
        self.error = error

    def fetch_planned_events(self, session, athlete_id, oldest, newest, log_cb=None):
        if self.error:
            raise self.error
        return self.events


def _quick_view(isolated_data_dir, api):
    from ui.quick_view import QuickView
    storage = StorageService(base_dir=str(isolated_data_dir))
    return QuickView(MockPage(), storage, api, None, lambda *a, **kw: None, TaskRunner())


def test_quick_view_has_plan_button(isolated_data_dir):
    qv = _quick_view(isolated_data_dir, _PlanApi())
    assert hasattr(qv, "plan_btn")


def test_plan_file_joins_the_drive_upload(isolated_data_dir):
    from config import PLAN_MD_DATA_FILE_NAME
    workout = {"id": 1, "category": "WORKOUT", "type": "Ride", "name": "Sweetspot",
               "start_date_local": _today_iso() + "T00:00:00"}
    qv = _quick_view(isolated_data_dir, _PlanApi([workout]))

    files, drive_files, note = qv._training_plan_files(None, "i42", build_profile({}), DEFAULT_CONFIG)

    assert files[0][0] == PLAN_MD_DATA_FILE_NAME and "Sweetspot" in files[0][1]
    assert drive_files[0][0] == PLAN_MD_DATA_FILE_NAME and drive_files[0][2] == "text/markdown"
    assert "1 Workout" in note and "14 Tage" in note


def test_failed_plan_does_not_break_the_export(isolated_data_dir):
    """Die absolvierten Einheiten sind wichtiger als der Plan."""
    qv = _quick_view(isolated_data_dir, _PlanApi(error=IntervalsApiError("Zugriff verweigert.")))

    files, drive_files, note = qv._training_plan_files(None, "i42", build_profile({}), DEFAULT_CONFIG)

    assert files == [] and drive_files == []
    assert "nicht aktualisiert" in note


def _today_iso() -> str:
    from datetime import date
    return date.today().isoformat()


def test_missing_power_curve_costs_exactly_one_request(monkeypatch):
    """Der konkrete Fall aus der Praxis: Einheit ohne Leistungsmesser."""
    from services import intervals_api as api_module
    monkeypatch.setattr(api_module.time, "sleep", lambda _s: None)

    api = IntervalsApiService()
    session = _CountingSession(404)

    assert api.fetch_power_curve_only(session, "12345") == {}
    assert session.calls == 1


def test_gdrive_request_refreshes_token_once_on_401(isolated_data_dir, monkeypatch):
    """Antwortet Google Drive trotz lokal gültigem Ablaufdatum mit HTTP 401,
    muss der Token einmalig automatisch erneuert und der Aufruf wiederholt werden."""
    storage = StorageService(base_dir=str(isolated_data_dir))
    gdrive = GDriveSyncService(storage)

    import time as _time
    gdrive._save_token({
        "access_token": "stale_token",
        "refresh_token": "valid_refresh",
        "expiry_time": _time.time() + 3600,
    })

    refreshed = []
    def fake_refresh():
        refreshed.append(True)
        return "fresh_token"
    monkeypatch.setattr(gdrive, "_refresh_token", fake_refresh)

    seen_headers = []
    class _Session401Then200:
        def request(self, method, url, headers=None, timeout=None, **kwargs):
            seen_headers.append(dict(headers or {}))
            if len(seen_headers) == 1:
                return _FakeResponse(401, {"error": "invalid_credentials"})
            return _FakeResponse(200, {"files": [{"id": "folder_123", "name": "Test"}]})

    gdrive._session = _Session401Then200()
    folder_id = gdrive.get_or_create_folder("Test")
    assert folder_id == "folder_123"
    assert len(refreshed) == 1
    assert seen_headers[0]["Authorization"] == "Bearer stale_token"
    assert seen_headers[1]["Authorization"] == "Bearer fresh_token"


def test_gdrive_sync_files_resolves_folder_only_once(isolated_data_dir, monkeypatch):
    """Bei mehreren Exportdateien darf die Ordner-ID nur einmal abgefragt werden."""
    storage = StorageService(base_dir=str(isolated_data_dir))
    gdrive = GDriveSyncService(storage)

    folder_lookups = []
    def fake_get_folder(folder_name, log_cb=None):
        folder_lookups.append(folder_name)
        return "resolved_folder_id"

    uploaded_calls = []
    def fake_upload(file_name, content_str, mime_type="text/markdown",
                    folder_name="", folder_id=None, log_cb=None):
        uploaded_calls.append((file_name, folder_id))
        return {"id": file_name}

    monkeypatch.setattr(gdrive, "get_or_create_folder", fake_get_folder)
    monkeypatch.setattr(gdrive, "upload_or_update_file", fake_upload)

    files = [
        ("gemini_quick_data.md", "# Quick", "text/markdown"),
        ("gemini_training_plan.md", "# Plan", "text/markdown"),
        ("gemini_quick_data.json", "{}", "application/json"),
    ]
    uploaded, errors = gdrive.sync_files(files, "NotebookLM_Intervals", folder_id=None)
    assert errors == []
    assert len(uploaded) == 3
    assert len(folder_lookups) == 1
    assert all(fid == "resolved_folder_id" for _, fid in uploaded_calls)


def test_mobile_layout_fits_xiaomi_17_hyperos_viewport(isolated_data_dir):
    """Prüft die Smartphone-UI-Ergonomie für Xiaomi 17 / HyperOS:
    Physisch 2656x1200 (gemessen 1220x2656 @ 520 dpi = ca. 369x817 dp)
    abzüglich HyperOS-Statusbar (~42 dp), Gestenleiste (~24 dp), AppBar (56 dp),
    NavigationBar (76 dp) und Page-Padding (2x12 dp) -> ca. 345x615 dp Body."""
    import flet as ft
    from ui.quick_view import QuickView
    from ui.history_view import HistoryView
    from ui.settings_view import SettingsView

    storage = StorageService(base_dir=str(isolated_data_dir))
    storage.save_all({"api_key": "secret", "athlete_id": "i999", "gdrive_auto_sync": True})
    gdrive = GDriveSyncService(storage)
    gdrive._load_token = lambda: {"access_token": "tok", "refresh_token": "ref", "expiry_time": 9999999999}

    page = MockPage()
    runner = TaskRunner()
    qv = QuickView(page, storage, IntervalsApiService(), gdrive, lambda *a, **kw: None, runner)
    hv = HistoryView(page, storage, IntervalsApiService(), gdrive, lambda *a, **kw: None, runner)
    sv = SettingsView(page, storage, IntervalsApiService(), gdrive, lambda *a, **kw: None, runner)

    # 1. Kein doppeltes Blitz-Emoji auf dem Primärbutton
    assert "⚡" not in str(qv.quicksync_btn.content)
    # 2. QuickView-Badges erkennen gdrive_auto_sync korrekt als aktiv
    qv._refresh_badges()
    assert "Drive" in qv.drive_badge_text.value
    assert "ICU" in qv.icu_badge_text.value

    # 3. Keine überladene 4er-Toolbar in QuickView (max. 2 Controls pro Action-Row auf ~345 dp)
    top_children = qv.content.controls
    rows_with_buttons = [c for c in top_children if isinstance(c, ft.Row)]
    for r in rows_with_buttons:
        assert len(r.controls) <= 2, f"Row hat zu viele Controls für 345 dp Breite: {len(r.controls)}"

    # 4. Rendering realistischer Aktivitäten (lange Titel, Rad + Lauf) inkl. Deep-Toggle
    qv.recent_activities = [
        {"id": "1", "type": "Ride", "start_date_local": "2026-11-14T08:00:00",
         "name": "Extrem langer Intervall-Block am Berg mit Sprint-Finale",
         "moving_time": 5400, "icu_weighted_avg_watts": 245, "icu_training_load": 118},
        {"id": "2", "type": "Run", "start_date_local": "2026-11-13T18:00:00",
         "name": "Lockerer Dauerlauf", "moving_time": 2700,
         "average_speed": 1000.0 / 270.0, "icu_training_load": 0},
    ]
    qv.item_states = [
        {"selected": True, "deep": True, "context": {"tags": ["heat"], "note": ""}},
        {"selected": False, "deep": False, "context": {"tags": [], "note": ""}},
    ]
    qv._render_activity_cards()
    assert len(qv.activity_list.controls) == 2
    qv._toggle_deep(1, True)
    assert qv.item_states[1]["deep"] is True

    # 5. Protokoll standardmäßig eingeklappt + Statuszeile mit max_lines=1 + Ellipsis
    assert qv.log_container.visible is False
    assert qv.status_text.max_lines == 1
    assert hv.log_container.visible is False
    assert hv.status_text.max_lines == 1
    qv._toggle_log_panel()
    assert qv.log_container.visible is True
    hv._toggle_log_panel()
    assert hv.log_container.visible is True

    # 6. SettingsView: Drive-Ordnername & Ordner-ID liegen auf schmalen Displays nicht nebeneinander
    for ctrl in sv.content.controls:
        # Keine verschachtelte Row soll sowohl gdrive_folder_field als auch gdrive_folder_id_field enthalten
        if hasattr(ctrl, "content") and hasattr(ctrl.content, "controls"):
            for inner in ctrl.content.controls:
                if isinstance(inner, ft.Row):
                    assert not (sv.gdrive_folder_field in inner.controls and sv.gdrive_folder_id_field in inner.controls)
    assert sv.profile_fallback_box.visible is False
    sv._toggle_profile_panel()
    assert sv.profile_fallback_box.visible is True


# =========================================================================
# Eingebauter OAuth-Client (1.5.1)
# =========================================================================

BUILTIN_ID = "999999999999-builtin.apps.googleusercontent.com"


@pytest.fixture
def builtin_client(monkeypatch):
    """Simuliert das beim Build erzeugte Modul oauth_builtin."""
    import types
    module = types.ModuleType("oauth_builtin")
    module.CLIENT_ID = BUILTIN_ID
    module.CLIENT_SECRET = "GOCSPX-eingebaut"
    monkeypatch.setitem(sys.modules, "oauth_builtin", module)
    return module


def test_builtin_client_used_when_nothing_stored(tmp_path, builtin_client):
    sync = GDriveSyncService(storage_service=StorageService(base_dir=str(tmp_path)))
    assert sync.has_credentials() is True
    assert sync.uses_builtin_credentials() is True
    assert sync.get_credentials() == (BUILTIN_ID, "GOCSPX-eingebaut")


def test_own_credentials_take_precedence_over_builtin(tmp_path, builtin_client):
    sync = GDriveSyncService(storage_service=StorageService(base_dir=str(tmp_path)))
    sync.save_credentials(VALID_ID, VALID_SECRET)
    assert sync.get_credentials() == (VALID_ID, VALID_SECRET)
    assert sync.uses_builtin_credentials() is False


def test_switching_client_drops_token(tmp_path, builtin_client):
    """Ein Token des eingebauten Clients lässt sich mit einem anderen nicht erneuern."""
    storage = StorageService(base_dir=str(tmp_path))
    sync = GDriveSyncService(storage_service=storage)
    storage.set("gdrive_token_json", {"access_token": "a", "refresh_token": "r"})
    assert sync.is_authenticated() is True
    sync.save_credentials(VALID_ID, VALID_SECRET)
    assert sync.is_authenticated() is False


def test_same_client_keeps_token(tmp_path):
    storage = StorageService(base_dir=str(tmp_path))
    sync = GDriveSyncService(storage_service=storage)
    sync.save_credentials(VALID_ID, VALID_SECRET)
    storage.set("gdrive_token_json", {"access_token": "a", "refresh_token": "r"})
    sync.save_credentials(VALID_ID, VALID_SECRET)
    assert sync.is_authenticated() is True


def test_prepare_bundle_writes_builtin_module(tmp_path, monkeypatch):
    import importlib.util
    import prepare_bundle
    client = tmp_path / "client.json"
    client.write_text(json.dumps({"installed": {
        "client_id": BUILTIN_ID, "client_secret": "GOCSPX-x", "project_id": "p"}}),
        encoding="utf-8")
    stage = tmp_path / "stage"
    stage.mkdir()
    monkeypatch.setenv("INTERVALSAI_OAUTH_CLIENT", str(client))
    assert prepare_bundle.write_builtin_oauth(str(stage)) is True
    spec = importlib.util.spec_from_file_location("ob", stage / "oauth_builtin.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert (module.CLIENT_ID, module.CLIENT_SECRET) == (BUILTIN_ID, "GOCSPX-x")
    assert "project_id" not in (stage / "oauth_builtin.py").read_text(encoding="utf-8")


def test_prepare_bundle_without_client_file(tmp_path, monkeypatch):
    import prepare_bundle
    monkeypatch.setenv("INTERVALSAI_OAUTH_CLIENT", str(tmp_path / "fehlt.json"))
    assert prepare_bundle.write_builtin_oauth(str(tmp_path)) is False
    assert not (tmp_path / "oauth_builtin.py").exists()


def test_builtin_module_never_in_repository():
    root = os.path.abspath(os.path.join(APP_DIR, ".."))
    for base, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in {".git", "build", "__pycache__", ".venv"}]
        assert "oauth_builtin.py" not in files, base
