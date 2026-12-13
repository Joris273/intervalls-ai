"""Gemeinsame Bausteine für Quick-, Schnellabruf- und Historien-Export.

Quick-View und History-View hatten diese Schritte zuvor jeweils eigenständig
ausgeschrieben — inklusive der Fehler, die dabei mehrfach vorkamen.
"""
import os
import sys

try:
    import app_paths
    import export_support
except ImportError:  # Entwicklungsmodus am PC
    _PARENT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
    if _PARENT not in sys.path:
        sys.path.insert(0, _PARENT)
    import app_paths
    import export_support

from config import GDRIVE_DEFAULT_FOLDER_NAME

# Aus dem gemeinsamen Modul, damit Desktop und Android dieselbe Taktung nutzen.
THROTTLE_SECONDS = export_support.THROTTLE_SECONDS
CACHE_FLUSH_INTERVAL = export_support.CACHE_FLUSH_INTERVAL
PLAN_DAYS_OPTIONS = export_support.PLAN_DAYS_OPTIONS
PLAN_DAYS_DEFAULT = export_support.PLAN_DAYS_DEFAULT
DETAIL_WEEKS_OPTIONS = export_support.DETAIL_WEEKS_OPTIONS
DETAIL_WEEKS_DEFAULT = export_support.DETAIL_WEEKS_DEFAULT
SPECIAL_EXPORT_MAX_ACTIVITIES = export_support.SPECIAL_EXPORT_MAX_ACTIVITIES
REFERENCE_DAYS = export_support.REFERENCE_DAYS
WELLNESS_LEAD_DAYS = export_support.WELLNESS_LEAD_DAYS


def normalize_detail_weeks(value) -> int:
    return export_support.normalize_detail_weeks(value)


def normalize_plan_days(value) -> int:
    """Gespeicherter Plan-Zeitraum → gültige Anzahl Tage (wie Desktop)."""
    return export_support.normalize_plan_days(value)


def strip_timeseries(activity: dict) -> dict:
    """Kürzt eine Einheit für den Cache — Ablauf identisch zur Desktop-Version.

    Liegt im gemeinsamen Modul, damit beide Apps dieselbe Kopier-Semantik nutzen:
    Das übergebene Objekt bleibt unangetastet.
    """
    return export_support.strip_timeseries(activity)


def select_new_activities(activities, cached_activities, limit: int = 5) -> list:
    """Neue Einheiten für den Schnellabruf — Auswahl identisch zur Desktop-Version."""
    return export_support.select_new_activities(activities, cached_activities, limit=limit)


def upsert_cache_activities(cache_activities: list, new_activities: list) -> list:
    """Fügt Einheiten in den Cache ein oder aktualisiert bestehende (Force Refresh)."""
    return export_support.upsert_cache_activities(cache_activities, new_activities)


def backfill_power_curves(api, session, cache_data: dict, should_cancel, status_cb=None,
                          save_cb=None, limit: int = 400) -> int:
    """Ergänzt fehlende Bestwerte-Kurven — Ablauf identisch zur Desktop-Version."""
    return export_support.backfill_power_curves(
        fetch_curve=lambda act_id: api.fetch_power_curve_only(session, act_id),
        cache_data=cache_data,
        should_cancel=should_cancel,
        status_cb=status_cb,
        save_cb=save_cb,
        limit=limit,
    )


def export_training_plan(api, session, athlete_id, profile: dict, conf: dict) -> tuple:
    """Plan-Dossier der geplanten Workouts — Ablauf identisch zur Desktop-Version.

    Gibt (markdown, anzahl_workouts, tage) zurück.
    """
    days = normalize_plan_days(conf.get("plan_days_ahead"))
    markdown, count = export_support.export_training_plan(api, session, athlete_id, profile, days)
    return markdown, count, days


def write_export_files(files) -> str:
    """Schreibt die Exporte ins Datenverzeichnis und gibt dessen Pfad zurück.

    `files` ist eine Liste aus (Dateiname, Inhalt). Schreibfehler werden bewusst
    weitergereicht: Wenn der Export nicht abgelegt werden kann, darf die App keinen
    Erfolg melden.
    """
    target_dir = app_paths.exports_dir()
    for file_name, content in files:
        path = os.path.join(target_dir, file_name)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(content)
        os.replace(tmp, path)
    return target_dir


def sync_to_drive(gdrive, conf: dict, files, log_cb=None):
    """Lädt die Exporte in Drive hoch, sofern verbunden und aktiviert.

    Gibt (hochgeladen, fehler) zurück. Fehler werden gemeldet, aber nicht geworfen:
    Der Export ist zu diesem Zeitpunkt bereits fertig und lokal gespeichert; ein
    fehlgeschlagener Upload darf daraus keinen Gesamtfehlschlag machen.
    """
    if not conf.get("gdrive_auto_sync", True) or not gdrive.is_authenticated():
        return [], []

    folder_name = conf.get("gdrive_folder_name") or GDRIVE_DEFAULT_FOLDER_NAME
    folder_id = conf.get("gdrive_folder_id") or None

    try:
        return gdrive.sync_files(files, folder_name=folder_name, folder_id=folder_id, log_cb=log_cb)
    except Exception as ex:
        return [], [str(ex)]


def select_backfill_activities(activities, cached_activities, exclude_ids=None) -> list:
    """Einheiten, die im Cache fehlen oder ohne volle Tiefenanalyse liegen."""
    return export_support.select_backfill_activities(activities, cached_activities, exclude_ids)


def select_detail_window(cached_activities, weeks) -> list:
    return export_support.select_detail_window(cached_activities, weeks)


def select_date_range(activities, first_day: str, last_day: str) -> list:
    return export_support.select_date_range(activities, first_day, last_day)


def process_full_depth(api, session, activities, wellness_map, profile, cache_data, **kwargs) -> dict:
    """Einheiten mit voller Tiefe verarbeiten und im Cache ablegen — siehe export_support."""
    return export_support.process_full_depth(api, session, activities, wellness_map, profile,
                                             cache_data, **kwargs)


def run_one_click(api, session, athlete_id, profile, cache_data, **kwargs) -> dict:
    """1-Klick-Lauf (letzte 7 Tage, Nachlauf, Historie, Detailarchiv) — siehe export_support."""
    return export_support.run_one_click(api, session, athlete_id, profile, cache_data, **kwargs)


def one_click_summary(run: dict, uploaded, errors, plan_note: str = "") -> tuple:
    """Abschlusszeile des 1-Klick-Laufs. Gibt (text, ist_fehler) zurück."""
    if run.get("quick_md"):
        head = f"✓ Letzte 7 Tage: {run.get('quick_count', 0)} Einheit(en)"
    elif run.get("cancelled") and run.get("window_ids"):
        head = "Abgebrochen – Quick-Export nicht aktualisiert"
    else:
        head = "Keine Einheit in den letzten 7 Tagen – Quick-Export unverändert"
    parts = [head, f"Historie + Detailarchiv ({run.get('detail_count', 0)} Einheiten)"]
    if run.get("backfilled"):
        parts.append(f"{run['backfilled']} ältere nachgeholt")
    if run.get("backfill_pending"):
        parts.append(f"{run['backfill_pending']} noch offen (nächster Klick)")
    if run.get("incomplete"):
        parts.append(f"{run['incomplete']} ohne Sekundendaten")
    if run.get("skipped"):
        parts.append(f"{run['skipped']} übersprungen")
    if run.get("removed"):
        parts.append(f"{run['removed']} gelöschte entfernt")
    if run.get("duplicates"):
        parts.append(f"{len(run['duplicates'])} mögliche Doppelaufzeichnung(en)")
    if run.get("wellness_error"):
        parts.append("ohne Erholungsdaten")
    if run.get("save_failed"):
        parts.append("Verlauf NICHT gespeichert")
    text = " · ".join(parts) + plan_note + sync_summary(uploaded, errors)
    is_error = bool(errors) or bool(run.get("save_failed"))
    return text, is_error


def one_click_details(run: dict, uploaded, errors) -> list:
    """Protokollzeilen je Datei und je Hinweis (für das ausklappbare Protokoll)."""
    lines = [f"Drive ✓ {name}" for name in uploaded or []]
    lines += [f"Drive ✗ {err}" for err in errors or []]
    for a, b in run.get("duplicates") or []:
        lines.append(f"Mögliche Doppelaufzeichnung: {a.get('name')} ({a.get('id')}) und "
                     f"{b.get('name')} ({b.get('id')}), Start {str(a.get('start_date_local'))[:16]}")
    if run.get("wellness_error"):
        lines.append(f"Erholungsdaten fehlen: {run['wellness_error']}")
    return lines


def sync_summary(uploaded, errors) -> str:
    """Formuliert eine kurze Rückmeldung zum Drive-Abgleich."""
    if errors:
        return f" · Drive-Sync unvollständig ({len(errors)} Fehler)"
    if uploaded:
        return " · Google Drive synchronisiert"
    return ""
