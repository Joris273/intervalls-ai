"""Gemeinsame Export-Hilfsschritte für Desktop- und Android-Version.

Enthält Abläufe, die Netzzugriff brauchen und deshalb nicht in das reine
`intervals_analysis.py` gehören — aber in beiden Apps identisch sein müssen.
"""
import math
import time
from datetime import date, timedelta

import intervals_analysis as analysis
import training_plan
from app_log import debug_log

# Pause zwischen zwei Anfragen, damit lange Nachläufe nicht ins Rate-Limit laufen.
#
# Gemessen an einem echten Abruf über 90 Tage: 59 Einheiten in 36 s, davon rund
# 24 s selbst verordnete Pause — die eigentliche Arbeit dauert etwa 0,2 s je
# Einheit. Kein einziges 429 in diesem Lauf. Der Wert liegt deshalb bei 0,25 s.
# Häufen sich Rate-Limit-Meldungen, ist das die erste Stellschraube.
THROTTLE_SECONDS = 0.25

# Nach wie vielen Einheiten der Zwischenstand gesichert wird.
CACHE_FLUSH_INTERVAL = 10

# Vermerk an einer Einheit, für die Intervals.icu dauerhaft keine Bestwerte-Kurve
# liefert (typischerweise Fahrten ohne Leistungsmesser). Ohne diesen Vermerk stand
# jede solche Einheit bei jedem Nachlauf erneut auf der Liste — der Abruf holte
# dieselben neun Kurven immer wieder, auch wenn gar kein neues Training dazukam.
NO_CURVE_FLAG = "power_curve_unavailable"

# Vermerk: Diese Einheit wurde mit voller Tiefenanalyse verarbeitet (Streams
# abgefragt, auch wenn sie nichts Auswertbares enthielten). Fehlt er und hat die
# Einheit auch keine Stream-Auswertung, holt der Nachlauf die Tiefe einmal nach.
DEEP_DONE_FLAG = analysis.DEEP_DONE_FLAG
DEEP_MISSING_FLAG = analysis.DEEP_MISSING_FLAG


# Version des Cache-Formats. Ältere Caches werden beim Laden einmalig und ohne
# Datenverlust angepasst (siehe migrate_cache). Das Feld liegt unter "meta";
# ältere App-Versionen lesen nur "activities" und stören sich nicht daran.
CACHE_SCHEMA_VERSION = 2

# Quick-Export des 1-Klick-Laufs: alle Einheiten dieser Anzahl Kalendertage
# (heute eingeschlossen).
QUICK_WINDOW_DAYS = 7

# Wie weit der 1-Klick-Lauf zurückschaut, um fehlende oder unvollständige
# Einheiten für Historie und Detailarchiv nachzuholen.
BACKFILL_LOOKBACK_DAYS = 365

# Zwei Aufzeichnungen derselben Sportart, die innerhalb dieser Spanne starten,
# sind vermutlich dasselbe Training aus zwei Quellen.
DUPLICATE_WINDOW_SEC = 300

# Wie weit der Trainingsplan-Export in die Zukunft schaut (Tage, heute eingeschlossen).
# Pläne aus TrainerDay reichen typischerweise 1,5 bis 2 Wochen voraus.
PLAN_DAYS_DEFAULT = 14
PLAN_DAYS_OPTIONS = (7, 14, 21, 28)


def needs_power_curve(act) -> bool:
    """Fehlt dieser Einheit eine Bestwerte-Kurve, die sich noch holen liesse?

    Läufe haben keine Wattkurve, und Einheiten mit dem Vermerk aus einem früheren
    Lauf werden nicht erneut angefragt.
    """
    if not isinstance(act, dict) or act.get("sport") == "running":
        return False
    if act.get(NO_CURVE_FLAG):
        return False
    return not ((act.get("deep_analysis") or {}).get("power_curve"))


def strip_timeseries(activity: dict) -> dict:
    """Entfernt die sekündlichen Zeitreihen vor dem Ablegen im Historien-Cache.

    Eine Zeitreihe umfasst bis zu 500 Punkte je Aktivität. Bei einem Jahresabruf mit
    mehreren hundert Einheiten war das der mit Abstand grösste Speicherposten — und
    die Historien-Ausgabe wertet die Zeitreihen ohnehin nicht aus (siehe
    `optimize_activity_for_history` in intervals_analysis.py).

    Liefert bewusst eine **Kopie**: Das übergebene Objekt bleibt unverändert. Der
    Schnellabruf baut seinen Bericht aus den vollständigen Objekten und legt erst
    danach die gekürzten Kopien ab — würde hier am Original gearbeitet, verlöre der
    Bericht stillschweigend seine Detailtiefe.
    """
    if not isinstance(activity, dict):
        return activity

    deep = activity.get("deep_analysis")
    if isinstance(deep, dict) and ("power_timeseries" in deep or "pace_timeseries" in deep):
        trimmed = dict(deep)
        series = trimmed.pop("power_timeseries", None) or trimmed.pop("pace_timeseries", None)
        trimmed.pop("pace_timeseries", None)
        # Das verdichtete Verlaufsprofil (60 Stützpunkte, ~1,5 KB) bleibt: Damit
        # zeigt das Detailarchiv den Verlauf auch Wochen später ohne neuen Abruf.
        if series and not trimmed.get(analysis.SERIES_PROFILE_KEY):
            profile = analysis.condense_series(series, analysis.SERIES_PROFILE_POINTS)
            if profile:
                trimmed[analysis.SERIES_PROFILE_KEY] = profile
        activity = dict(activity)
        activity["deep_analysis"] = trimmed

    return activity


def _sanitize_non_finite(obj):
    """Ersetzt NaN/±Unendlich (aus älteren Caches) durch None. Liefert (obj, geändert)."""
    if isinstance(obj, float) and not math.isfinite(obj):
        return None, True
    if isinstance(obj, dict):
        changed = False
        for key, value in list(obj.items()):
            new, did = _sanitize_non_finite(value)
            if did:
                obj[key] = new
                changed = True
        return obj, changed
    if isinstance(obj, list):
        changed = False
        for idx, value in enumerate(obj):
            new, did = _sanitize_non_finite(value)
            if did:
                obj[idx] = new
                changed = True
        return obj, changed
    return obj, False


def migrate_cache(cache_data: dict) -> bool:
    """Passt einen älteren Cache einmalig und ohne Datenverlust an. True = geändert.

    Version 1 → 2:
    - Der Vermerk „keine Bestwerte-Kurve" wurde bis 1.4.1 auch nach Netzaussetzern
      gesetzt. Er wird einmal entfernt; der nächste Nachlauf fragt die betroffenen
      Einheiten neu an und setzt ihn nur noch bei echtem 404/422.
    - NaN/Unendlich aus alten Einträgen wird zu „kein Wert".
    Keine Einheit wird entfernt, kein Feld umbenannt.
    """
    if not isinstance(cache_data, dict):
        return False
    meta = cache_data.get("meta") if isinstance(cache_data.get("meta"), dict) else {}
    version = meta.get("schema") if isinstance(meta.get("schema"), int) else 1
    if version >= CACHE_SCHEMA_VERSION:
        return False

    for act in cache_data.get("activities") or []:
        if isinstance(act, dict):
            act.pop(NO_CURVE_FLAG, None)
            _sanitize_non_finite(act)

    meta["schema"] = CACHE_SCHEMA_VERSION
    cache_data["meta"] = meta
    return True


def has_full_depth(act) -> bool:
    """Liegt die Einheit mit vollständiger Tiefenanalyse im Cache?"""
    return analysis.has_full_depth(act)


def _activity_day(act) -> str:
    return str((act or {}).get("start_date_local") or (act or {}).get("date") or "")[:10]


def select_recent_window(activities, days: int = QUICK_WINDOW_DAYS, today: date = None) -> list:
    """Alle Einheiten der letzten `days` Kalendertage (heute eingeschlossen), neueste zuerst.

    Grundlage des 1-Klick-Exports: Er zeigt immer die ganze letzte Woche, nicht nur
    das, was seit dem letzten Klick neu ist. Dadurch liefert ein zweiter Klick
    dasselbe, nachgetragene Notizen kommen mit, und ein gescheiterter Upload heilt
    sich beim nächsten Klick selbst.
    """
    first_day = ((today or date.today()) - timedelta(days=max(1, int(days)) - 1)).isoformat()
    picked = [a for a in (activities or [])
              if isinstance(a, dict) and _activity_day(a) >= first_day]
    picked.sort(key=lambda a: str(a.get("start_date_local") or a.get("date") or ""), reverse=True)
    return picked


def select_backfill_activities(activities, cached_activities, exclude_ids=None,
                               limit: int = None) -> list:
    """Einheiten, die im Cache fehlen oder dort ohne volle Tiefenanalyse liegen.

    `activities` ist die Aktivitätenliste von Intervals.icu, `exclude_ids` die
    Einheiten, die im selben Lauf ohnehin verarbeitet werden. Neueste zuerst.
    """
    cache_by_id = {str(a.get("id")): a for a in (cached_activities or [])
                   if isinstance(a, dict) and a.get("id") is not None}
    skip = {str(i) for i in (exclude_ids or [])}
    pending = []
    for act in activities or []:
        if not isinstance(act, dict) or act.get("id") is None:
            continue
        act_id = str(act.get("id"))
        if act_id in skip:
            continue
        cached = cache_by_id.get(act_id)
        if cached is None or not has_full_depth(cached):
            pending.append(act)
    pending.sort(key=lambda a: str(a.get("start_date_local") or ""), reverse=True)
    return pending[:limit] if limit else pending


def remove_deleted_in_window(cached_activities, api_activities, first_day: str) -> tuple:
    """Entfernt Cache-Einheiten ab `first_day`, die Intervals.icu nicht mehr kennt.

    Nur für einen Zeitraum, für den die Aktivitätenliste vollständig vorliegt
    (das Fenster des 1-Klick-Laufs). Gibt (neue_liste, anzahl_entfernt) zurück.
    """
    known = {str(a.get("id")) for a in (api_activities or []) if isinstance(a, dict)}
    kept, removed = [], 0
    for act in cached_activities or []:
        if (isinstance(act, dict) and _activity_day(act) >= first_day
                and str(act.get("id")) not in known):
            removed += 1
            continue
        kept.append(act)
    return kept, removed


def select_new_activities(activities, cached_activities, limit: int = 5) -> list:
    """Wählt die Einheiten aus, die noch nicht im Historien-Cache liegen.

    Grundlage des Schnellabrufs nach dem Training: Was bereits exportiert wurde,
    steht mit seiner ID im Cache — mehr braucht es nicht, um „neu" zu erkennen.

    Sortiert von der jüngsten zur ältesten und begrenzt auf `limit`. Die Grenze
    ist der Schutz für den allerersten Einsatz: Bei leerem Cache gälte sonst der
    gesamte abgefragte Zeitraum als neu und aus dem Schnellabruf würde ein
    Dauerlauf.
    """
    known = {str(a.get("id")) for a in (cached_activities or [])
             if isinstance(a, dict) and a.get("id") is not None}

    fresh = [a for a in (activities or [])
             if isinstance(a, dict) and str(a.get("id")) not in known]
    fresh.sort(key=lambda a: str(a.get("start_date_local") or ""), reverse=True)
    return fresh[:limit] if limit else fresh


def backfill_power_curves(fetch_curve, cache_data: dict, should_cancel=None,
                          status_cb=None, save_cb=None, limit: int = 400,
                          throttle: float = THROTTLE_SECONDS) -> int:
    """Ergänzt fehlende Bestwerte-Kurven in bereits gecachten Einheiten.

    Einheiten ohne Tiefenanalyse — vor allem strukturierte Indoor-Workouts wie
    Zwift-Intervalle oder FTP-Tests — haben keine `power_curve` und fehlten dadurch
    in der Bestwerte-Entwicklung. Gerade sie enthalten aber typischerweise die
    höchsten 5- und 20-Minuten-Werte, sodass die Entwicklung ohne diesen Nachlauf
    systematisch zu niedrig ausfiele.

    `fetch_curve` erhält eine Aktivitäts-ID und liefert die Kurve als Dict. Es wird
    ausschliesslich der Kurven-Endpunkt abgefragt, kein Stream heruntergeladen.

    Liefert die API keine Kurve, wird das an der Einheit vermerkt und beim nächsten
    Lauf nicht erneut versucht — sonst fragt jeder Abruf dieselben Einheiten ohne
    Leistungsmesser wieder ab, ohne je etwas zu gewinnen.

    Gibt die Zahl der ergänzten Kurven zurück.
    """
    activities = (cache_data or {}).get("activities") or []
    pending = [a for a in activities if needs_power_curve(a)]
    pending = pending[:limit]
    if not pending:
        return 0

    filled = 0
    changed = 0
    for idx, act in enumerate(pending):
        if should_cancel and should_cancel():
            break

        if status_cb and idx % 5 == 0:
            status_cb(f"Ergänze Bestwerte-Kurven ({idx + 1}/{len(pending)})...")

        try:
            curve = fetch_curve(act.get("id"))
        except Exception as ex:
            # Eine einzelne fehlende Kurve darf den Nachlauf nicht beenden. Hier wird
            # bewusst kein Vermerk gesetzt: Ein Netzwerkaussetzer ist kein Beleg dafür,
            # dass es die Kurve nicht gibt.
            debug_log(f"[backfill] Kurve für {act.get('id')} übersprungen: {ex}")
            continue

        if curve:
            deep = dict(act.get("deep_analysis") or {})
            deep["power_curve"] = curve
            act["deep_analysis"] = deep
            filled += 1
        else:
            # Antwort erhalten, aber keine Kurve darin: Diese Einheit hat keine.
            act[NO_CURVE_FLAG] = True
        changed += 1

        if save_cb and idx % CACHE_FLUSH_INTERVAL == CACHE_FLUSH_INTERVAL - 1:
            save_cb(cache_data)

        if throttle:
            time.sleep(throttle)

    if save_cb and changed:
        save_cb(cache_data)
    return filled


def normalize_plan_days(value) -> int:
    """Gespeicherte Einstellung → gültige Anzahl Tage; Unbekanntes fällt auf den Standard."""
    try:
        days = int(str(value).strip())
    except (TypeError, ValueError):
        return PLAN_DAYS_DEFAULT
    return days if days in PLAN_DAYS_OPTIONS else PLAN_DAYS_DEFAULT


def plan_window(days, today: date = None) -> tuple:
    """(ältester, jüngster) Tag des Plan-Zeitraums als ISO-Datum, heute eingeschlossen."""
    start = today or date.today()
    end = start + timedelta(days=normalize_plan_days(days) - 1)
    return start.isoformat(), end.isoformat()


def export_training_plan(api, session, athlete_id, profile: dict, days,
                         today: date = None, log_cb=None) -> tuple:
    """Holt die geplanten Workouts und baut daraus das Plan-Dossier.

    Der einzige Ablauf, den Desktop und Android für den Trainingsplan nutzen — damit
    beide dieselbe Datei erzeugen. Gibt (markdown, anzahl_workouts) zurück.
    Netzwerkfehler werden weitergereicht; ob sie einen umgebenden Export kippen,
    entscheidet der Aufrufer.
    """
    oldest, newest = plan_window(days, today)
    events = api.fetch_planned_events(session, athlete_id, oldest, newest, log_cb=log_cb)
    workouts = [training_plan.extract_planned_workout(event, profile)
                for event in training_plan.select_planned_workouts(events, oldest, newest)]
    markdown = training_plan.build_plan_markdown(workouts, profile, oldest, newest)
    return markdown, len(workouts)


def upsert_cache_activities(cache_activities: list, new_activities: list) -> list:
    """Fügt Einheiten in den Historien-Cache ein oder aktualisiert bestehende.

    - Entfernt vor dem Ablegen sekündliche Zeitreihen via `strip_timeseries`.
    - Ist eine Einheit (anhand ihrer ID) bereits im Cache vorhanden, wird sie an ihrer
      bisherigen Position aktualisiert (Force Refresh / Überschreiben von Notizen, RPE,
      korrigierten Intervallen).
    - Neue Einheiten werden hinzugefügt.
    - Liefert eine neue Liste, sortiert nach Startdatum absteigend.
    """
    id_map = {}
    result = []

    for act in (cache_activities or []):
        if not isinstance(act, dict):
            continue
        act_id = str(act.get("id")) if act.get("id") is not None else None
        if act_id:
            id_map[act_id] = len(result)
        result.append(dict(act))

    for act in (new_activities or []):
        if not isinstance(act, dict):
            continue
        trimmed = strip_timeseries(act)
        act_id = str(trimmed.get("id")) if trimmed.get("id") is not None else None
        if act_id and act_id in id_map:
            result[id_map[act_id]] = _merge_with_cached(result[id_map[act_id]], trimmed)
        else:
            if act_id:
                id_map[act_id] = len(result)
            result.append(trimmed)

    result.sort(key=lambda a: str(a.get("start_date_local") or a.get("date") or ""), reverse=True)
    return result


# Felder, die eine Neuverarbeitung nicht liefern kann, wenn der zugehörige Abruf
# diesmal ausfiel oder die Angabe nur beim ersten Export gemacht wurde.
_KEEP_IF_MISSING = ("context_factors", "recovery_context")


def _merge_with_cached(old: dict, new: dict) -> dict:
    """Neue Fassung einer Einheit, ohne Vorhandenes zu verlieren.

    Die neue Fassung gewinnt (korrigierte Intervalle, Notizen, RPE). Erhalten
    bleiben aber eigene Kontextangaben und Erholungsdaten, wenn sie in der neuen
    Fassung fehlen, und eine vorhandene Tiefenanalyse, wenn der Stream-Abruf diesmal
    scheiterte — eine Neuverarbeitung darf den Cache nie ärmer machen.
    """
    merged = dict(new)
    for key in _KEEP_IF_MISSING:
        if not merged.get(key) and old.get(key):
            merged[key] = old[key]

    if has_full_depth(merged):
        return merged  # frische, vollständige Tiefenanalyse gewinnt

    old_deep = old.get("deep_analysis") if isinstance(old.get("deep_analysis"), dict) else {}
    new_deep = merged.get("deep_analysis") if isinstance(merged.get("deep_analysis"), dict) else {}
    if old_deep:
        merged["deep_analysis"] = {**old_deep, **new_deep}
    if has_full_depth(old):
        # Die alte Tiefe ist vollständig: kein Grund, sie erneut zu holen.
        merged.pop(DEEP_MISSING_FLAG, None)
        merged[DEEP_DONE_FLAG] = True
    return merged


# ---------------------------------------------------------------------------
# Detailarchiv und 1-Klick-Lauf
# ---------------------------------------------------------------------------

DETAIL_WEEKS_OPTIONS = analysis.DETAIL_WEEKS_OPTIONS
DETAIL_WEEKS_DEFAULT = analysis.DETAIL_WEEKS_DEFAULT

# Spezialexport: höchstens so viele Einheiten je Lauf (rund 300.000 Wörter, gut
# unter der Grenze von 500.000 Wörtern je Quelle in Gemini Notebook).
SPECIAL_EXPORT_MAX_ACTIVITIES = 150

# Vergleichszeitraum der Einordnung je Einheit (Tage).
REFERENCE_DAYS = 90

# Vorlauf der Wellness-Abfrage vor der ältesten Einheit, damit sich Baselines
# (HRV, Ruhe-HF, Schlaf) rechnen lassen.
WELLNESS_LEAD_DAYS = 42


def normalize_detail_weeks(value) -> int:
    """Gespeicherte Einstellung → gültige Wochenzahl des Detailarchivs."""
    try:
        weeks = int(str(value).strip())
    except (TypeError, ValueError):
        return DETAIL_WEEKS_DEFAULT
    return weeks if weeks in DETAIL_WEEKS_OPTIONS else DETAIL_WEEKS_DEFAULT


def select_detail_window(cached_activities, weeks, today: date = None) -> list:
    """Einheiten der letzten `weeks` Wochen aus dem Cache (heute eingeschlossen)."""
    days = normalize_detail_weeks(weeks) * 7
    first_day = ((today or date.today()) - timedelta(days=days - 1)).isoformat()
    return [a for a in (cached_activities or [])
            if isinstance(a, dict) and _activity_day(a) >= first_day]


def select_date_range(activities, first_day: str, last_day: str) -> list:
    """Einheiten zwischen zwei ISO-Tagen (beide eingeschlossen), neueste zuerst."""
    picked = [a for a in (activities or [])
              if isinstance(a, dict) and first_day <= _activity_day(a) <= last_day]
    picked.sort(key=lambda a: str(a.get("start_date_local") or a.get("date") or ""), reverse=True)
    return picked


def _start_seconds(act):
    from datetime import datetime
    raw = str((act or {}).get("start_date_local") or (act or {}).get("date") or "")[:19]
    try:
        return datetime.strptime(raw, "%Y-%m-%dT%H:%M:%S").timestamp()
    except ValueError:
        return None


def find_possible_duplicates(activities, window_sec: int = DUPLICATE_WINDOW_SEC) -> list:
    """Paare gleicher Sportart, die innerhalb von `window_sec` starten (nur Hinweis).

    Gibt eine Liste von (aktivität_a, aktivität_b) zurück. Nichts wird entfernt:
    Ob es wirklich dieselbe Einheit aus zwei Quellen ist, entscheidet die Nutzerin.
    """
    rows = []
    for act in activities or []:
        if not isinstance(act, dict):
            continue
        start = _start_seconds(act)
        if start is not None:
            rows.append((start, analysis.sport_of(act.get("type")) if act.get("type")
                         else act.get("sport"), act))
    rows.sort(key=lambda r: r[0])
    pairs = []
    for i, (start, sport, act) in enumerate(rows):
        for start2, sport2, act2 in rows[i + 1:]:
            if start2 - start > window_sec:
                break
            if sport2 == sport and str(act2.get("id")) != str(act.get("id")):
                pairs.append((act, act2))
    return pairs


def _carry_over_context(processed: dict, cached_by_id: dict) -> dict:
    """Übernimmt eigene Kontextangaben aus dem Cache in eine frisch verarbeitete Einheit."""
    old = cached_by_id.get(str(processed.get("id")))
    if old and not processed.get("context_factors") and old.get("context_factors"):
        processed = dict(processed)
        processed["context_factors"] = old["context_factors"]
    return processed


def process_full_depth(api, session, activities, wellness_map, profile, cache_data, *,
                       should_cancel=None, status_cb=None, save_cb=None,
                       progress=(0.0, 1.0), label="Analysiere", keep_full=False,
                       throttle: float = THROTTLE_SECONDS) -> dict:
    """Verarbeitet Einheiten mit voller Tiefenanalyse und legt sie im Cache ab.

    Fehlerisoliert (eine defekte Einheit kostet nicht den Lauf), abbrechbar und
    mit Zwischensicherung alle CACHE_FLUSH_INTERVAL Einheiten. Mit `keep_full`
    werden die vollständigen Objekte (mit Zeitreihe) zusätzlich zurückgegeben —
    für Berichte, die das Verlaufsprofil in voller Auflösung brauchen.

    Ergebnis: {"full": [...], "done": n, "skipped": n, "incomplete": n,
               "cancelled": bool, "save_failed": bool}
    """
    result = {"full": [], "done": 0, "skipped": 0, "incomplete": 0,
              "cancelled": False, "save_failed": False}
    total = len(activities or [])
    lo, hi = progress
    cached_by_id = {str(a.get("id")): a for a in cache_data.get("activities") or []
                    if isinstance(a, dict)}
    pending_flush = 0
    for idx, act in enumerate(activities or []):
        if should_cancel and should_cancel():
            result["cancelled"] = True
            break
        if status_cb:
            status_cb(lo + (hi - lo) * (idx / max(total, 1)),
                      f"[{idx + 1}/{total}] {label}: {act.get('name') or act.get('id')}...")
        try:
            processed = api.process_single_activity(session, act, wellness_map,
                                                    do_deep=True, profile=profile)
        except Exception as ex:
            result["skipped"] += 1
            debug_log(f"[process_full_depth] Einheit {act.get('id')} übersprungen: {ex}")
            processed = None

        if processed is not None:
            processed = _carry_over_context(processed, cached_by_id)
            if processed.get(DEEP_MISSING_FLAG):
                result["incomplete"] += 1
            if keep_full:
                result["full"].append(processed)
            cache_data["activities"] = upsert_cache_activities(
                cache_data.get("activities") or [], [processed])
            result["done"] += 1
            pending_flush += 1

        if save_cb and pending_flush >= CACHE_FLUSH_INTERVAL:
            if save_cb(cache_data) is False:
                result["save_failed"] = True
            pending_flush = 0
        if throttle:
            time.sleep(throttle)

    if save_cb and pending_flush:
        if save_cb(cache_data) is False:
            result["save_failed"] = True
    return result


def run_one_click(api, session, athlete_id, profile, cache_data, *, include_wellness=True,
                  detail_weeks=DETAIL_WEEKS_DEFAULT, should_cancel=None, status_cb=None,
                  save_cb=None, today: date = None,
                  throttle: float = THROTTLE_SECONDS) -> dict:
    """Der 1-Klick-Lauf „Nach dem Training“, ohne Oberfläche.

    1. Aktivitätenliste und Wellness eines Jahres (je eine Anfrage).
    2. Alle Einheiten der letzten 7 Kalendertage frisch mit voller Tiefe; im Fenster
       gelöschte Einheiten verlassen den Cache.
    3. Nachlauf: ältere Einheiten, die im Cache fehlen oder ohne Tiefe liegen
       (beim ersten Lauf der Bestand, danach meist keine). Ein Abbruch beendet nur
       den Nachlauf; der nächste Klick setzt fort.
    4. Quick-Export aus den vollständigen Objekten, Historie und Detailarchiv aus
       dem Cache.

    `status_cb(anteil, text)` meldet den Fortschritt, `save_cb(cache)` sichert
    den Cache (Rückgabe False = Speichern fehlgeschlagen). Der Aufrufer schreibt
    und lädt die Dateien hoch. Ergebnis siehe `result` unten.
    """
    today = today or date.today()
    status = status_cb or (lambda _p, _t: None)
    result = {"quick_md": None, "quick_count": 0, "history_md": None, "details_md": None,
              "window_ids": [], "skipped": 0, "incomplete": 0, "removed": 0,
              "backfilled": 0, "backfill_pending": 0, "cancelled": False,
              "save_failed": False, "duplicates": [], "wellness_error": None,
              "detail_count": 0, "quick_activities": [], "wellness_map": {}}

    status(0.08, "Lade Aktivitätenliste (12 Monate)...")
    activities = api.fetch_activities_since(session, athlete_id, BACKFILL_LOOKBACK_DAYS)

    wellness_map = {}
    if include_wellness:
        status(0.12, "Lade Erholungsdaten...")
        oldest = (today - timedelta(days=BACKFILL_LOOKBACK_DAYS + WELLNESS_LEAD_DAYS)).isoformat()
        wellness_map = api.fetch_wellness_map(session, athlete_id, oldest, today.isoformat())
        result["wellness_error"] = getattr(api, "wellness_error", None)

    window = select_recent_window(activities, QUICK_WINDOW_DAYS, today=today)
    result["window_ids"] = [str(a.get("id")) for a in window]
    result["duplicates"] = find_possible_duplicates(window)
    first_day = (today - timedelta(days=QUICK_WINDOW_DAYS - 1)).isoformat()
    kept, removed = remove_deleted_in_window(cache_data.get("activities") or [], activities,
                                             first_day)
    cache_data["activities"] = kept
    result["removed"] = removed

    # --- Die letzten 7 Tage, frisch und vollständig ---
    quick = process_full_depth(api, session, window, wellness_map, profile, cache_data,
                               should_cancel=should_cancel, status_cb=status_cb,
                               save_cb=save_cb, progress=(0.15, 0.4),
                               label="Analysiere", keep_full=True, throttle=throttle)
    result["skipped"] += quick["skipped"]
    result["incomplete"] += quick["incomplete"]
    result["save_failed"] |= quick["save_failed"]
    result["cancelled"] = quick["cancelled"]

    # --- Nachlauf älterer Einheiten ---
    if not result["cancelled"]:
        pending = select_backfill_activities(activities, cache_data.get("activities"),
                                             exclude_ids=result["window_ids"])
        if pending:
            back = process_full_depth(api, session, pending, wellness_map, profile, cache_data,
                                      should_cancel=should_cancel, status_cb=status_cb,
                                      save_cb=save_cb, progress=(0.4, 0.8),
                                      label="Nachlauf", throttle=throttle)
            result["backfilled"] = back["done"]
            result["skipped"] += back["skipped"]
            result["incomplete"] += back["incomplete"]
            result["save_failed"] |= back["save_failed"]
            result["cancelled"] = back["cancelled"]
        result["backfill_pending"] = len(select_backfill_activities(
            activities, cache_data.get("activities"), exclude_ids=result["window_ids"]))

    # Bestwerte-Kurven für Einheiten ohne Stream-Kurve (z. B. ohne Leistungsmesser).
    if not result["cancelled"]:
        backfill_power_curves(lambda act_id: api.fetch_power_curve_only(session, act_id),
                              cache_data, should_cancel=should_cancel,
                              status_cb=lambda text: status(0.82, text),
                              save_cb=save_cb, throttle=throttle)

    # --- Berichte ---
    history = cache_data.get("activities") or []
    complete_window = not quick["cancelled"]
    if quick["full"] and complete_window:
        status(0.85, "Erstelle Quick-Export...")
        result["quick_md"] = analysis.build_quick_markdown(
            quick["full"], profile, wellness_map, history_activities=history,
            reference_days=REFERENCE_DAYS)
        result["quick_count"] = len(quick["full"])
        result["quick_activities"] = quick["full"]
    result["wellness_map"] = wellness_map

    status(0.88, "Erstelle Historie und Detailarchiv...")
    result["history_md"] = analysis.build_history_markdown(history, profile, wellness_map)
    detail_acts = select_detail_window(history, detail_weeks, today=today)
    result["detail_count"] = len(detail_acts)
    result["details_md"] = analysis.build_detail_markdown(
        detail_acts, profile, wellness_map, history_activities=history,
        reference_days=REFERENCE_DAYS,
        scope_note=f"Letzte {normalize_detail_weeks(detail_weeks)} Wochen aus dem lokalen Verlauf.")

    if save_cb and save_cb(cache_data) is False:
        result["save_failed"] = True
    return result
