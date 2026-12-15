"""Intervals.icu API-Client und Integrationsschicht (Gemeinsamer Kern für Desktop und Mobile).

Bindet die Analyse-Logik aus `intervals_analysis.py` ein, die als einzige Quelle im
Projekt-Root liegt und beim Build in das App-Bundle gestaged wird.
"""
import os
import sys
import time
from datetime import date, datetime, timedelta

import requests
from requests.auth import HTTPBasicAuth

import intervals_analysis as analysis

API_BASE = "https://intervals.icu/api/v1"

# Aktivitäts-Filter
RUN_TYPES = analysis.RUN_TYPES
OUTDOOR_RIDE_TYPES = analysis.OUTDOOR_RIDE_TYPES
VALID_ACTIVITY_TYPES = ({"Ride", "VirtualRide", "GravelRide", "MountainBikeRide", "Indoor"} | RUN_TYPES)

# Zeitlimit einzelner Anfragen in Sekunden.
REQUEST_TIMEOUT = 15

# Wie weit die Körperwerte zurückblicken: genug für den 28-Tage-Trend und den
# letzten VO2max-Wert (Garmin schätzt ihn nur alle paar Wochen neu).
BODY_METRICS_DAYS = 90


class IntervalsApiError(Exception):
    """API-Fehler mit einer für Endnutzer verständlichen Meldung."""

    def __init__(self, message: str, status_code: int = None):
        super().__init__(message)
        self.status_code = status_code


def is_permanent_absence(error) -> bool:
    """Belegt der Fehler, dass es die Daten nicht gibt (404/422)?

    Nur dann darf eine Einheit dauerhaft als „ohne Kurve" oder „ohne Streams"
    gelten. Netzfehler, 5xx und 429 sind vorübergehend und kein Beleg.
    """
    return isinstance(error, IntervalsApiError) and error.status_code in (404, 422)


def friendly_error(error) -> str:
    """Übersetzt Netzwerk- und HTTP-Fehler in eine verständliche deutsche Meldung."""
    if isinstance(error, IntervalsApiError):
        return str(error)

    if isinstance(error, requests.exceptions.Timeout):
        return "Zeitüberschreitung – Intervals.icu antwortet gerade nicht."
    if isinstance(error, requests.exceptions.ConnectionError):
        return "Keine Internetverbindung. Bitte Verbindung prüfen und erneut versuchen."

    if isinstance(error, requests.exceptions.HTTPError) and error.response is not None:
        return _message_for_status(error.response.status_code)

    return str(error)


def _message_for_status(status_code: int) -> str:
    if status_code == 401:
        return "API-Key ungültig. Bitte in den Einstellungen prüfen."
    if status_code == 403:
        return "Zugriff verweigert. Der API-Key hat keine Berechtigung für diese Daten."
    if status_code == 404:
        return "Daten nicht gefunden (404)."
    if status_code == 422:
        return "Intervals.icu hat die Anfrage abgelehnt (422)."
    if status_code == 429:
        return "Zu viele Anfragen. Bitte einen Moment warten."
    if 500 <= status_code < 600:
        return f"Intervals.icu ist momentan nicht erreichbar (Serverfehler {status_code})."
    return f"Unerwartete Antwort von Intervals.icu (HTTP {status_code})."


def parse_pace_to_speed(pace_text):
    """Wandelt eine Pace-Angabe ("m:ss" pro km oder Sekunden) in m/s um."""
    text = str(pace_text or "").strip()
    if not text:
        return None
    try:
        if ":" in text:
            minutes, seconds = text.split(":", 1)
            sec_per_km = int(minutes) * 60 + int(seconds)
        else:
            sec_per_km = int(float(text.replace(",", ".")))
    except (ValueError, TypeError):
        return None
    return (1000.0 / sec_per_km) if sec_per_km > 0 else None


def _to_int(value, default):
    try:
        return int(float(str(value).strip().replace(",", ".")))
    except (ValueError, TypeError, AttributeError):
        return default


def _to_float(value, default):
    try:
        return float(str(value).strip().replace(",", "."))
    except (ValueError, TypeError, AttributeError):
        return default


def _zone_definitions(sport_settings: dict) -> dict:
    """Übernimmt Zonengrenzen aus den sportSettings, falls vorhanden."""
    out = {}
    for target, candidates in (
        ("power_zones", ("power_zones", "powerZones", "zones")),
        ("hr_zones", ("hr_zones", "hrZones")),
        ("pace_zones", ("pace_zones", "paceZones")),
        ("power_zone_names", ("power_zone_names", "powerZoneNames")),
        ("hr_zone_names", ("hr_zone_names", "hrZoneNames")),
        ("pace_zone_names", ("pace_zone_names", "paceZoneNames")),
    ):
        for name in candidates:
            value = sport_settings.get(name)
            if isinstance(value, list) and value:
                out[target] = value
                break
    return out


def _sweet_spot_band(sport_settings: dict) -> dict:
    """Grenzen des Sweetspot-Bandes (Zusatzzone „SS") in % der FTP, falls gesetzt."""
    low = _positive(sport_settings.get("sweet_spot_min"))
    high = _positive(sport_settings.get("sweet_spot_max"))
    if low and high and low < high:
        return {"sweet_spot_pct": [low, high]}
    return {}


RIDE_SETTING_TYPES = {"Ride", "VirtualRide", "GravelRide", "MountainBikeRide"}

# Herkunftsangaben für den Bericht: Die KI soll sehen, ob ein Wert gemessen oder
# eingetragen ist.
SOURCE_API = "Intervals.icu"
SOURCE_WELLNESS = "Intervals.icu Wellness"
SOURCE_MANUAL = "Profileintrag"


def _positive(value):
    number = _to_float(value, None)
    return number if number and number > 0 else None


def age_from_birthdate(birthdate, today: date = None):
    """Alter in Jahren aus einem ISO-Datum („1990-06-15"); None, wenn unlesbar."""
    try:
        born = datetime.strptime(str(birthdate)[:10], "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return None
    today = today or date.today()
    return today.year - born.year - ((today.month, today.day) < (born.month, born.day))


def parse_athlete_settings(athlete: dict) -> dict:
    """Schwellen je Sport und Athletenwerte aus der Antwort von `/athlete/0`.

    Einzige Stelle, die `sportSettings` liest — Desktop und App nutzen sie beide.
    Rad hat zwei FTP-Werte: `ftp` gilt draussen, `indoor_ftp` auf der Rolle.
    """
    athlete = athlete or {}
    thresholds = {"cycling": {}, "running": {}}

    for ss in athlete.get("sportSettings") or []:
        if not isinstance(ss, dict):
            continue
        types = set(ss.get("types") or [])
        if types & analysis.RUN_TYPES:
            thresholds["running"] = {
                "ftp": _positive(ss.get("ftp")),
                "threshold_speed": _positive(ss.get("threshold_pace")),  # in m/s
                "lthr": _positive(ss.get("lthr")),
                "max_hr": _positive(ss.get("max_hr")),
                **_zone_definitions(ss),
            }
        elif types & RIDE_SETTING_TYPES:
            outdoor = _positive(ss.get("ftp"))
            indoor = _positive(ss.get("indoor_ftp"))
            thresholds["cycling"] = {
                # "ftp" bleibt als allgemeiner Wert erhalten (Zonen, Trainingsplan).
                "ftp": outdoor or indoor,
                "ftp_outdoor": outdoor,
                # Nur ein eigener Indoor-Wert. Fehlt er, gilt auf der Rolle die
                # allgemeine FTP (analysis.activity_ftp) — im Profil soll dann aber
                # nicht „FTP drinnen" mit dem Outdoor-Wert stehen.
                "ftp_indoor": indoor,
                "w_prime": _positive(ss.get("w_prime")),
                "p_max": _positive(ss.get("p_max")),
                "lthr": _positive(ss.get("lthr")),
                "max_hr": _positive(ss.get("max_hr")),
                **_sweet_spot_band(ss),
                **_zone_definitions(ss),
            }

    return {
        "thresholds": thresholds,
        "athlete": {
            "weight_kg": _positive(athlete.get("icu_weight")) or _positive(athlete.get("weight")),
            "age": age_from_birthdate(athlete.get("icu_date_of_birth")),
            "resting_hr": _positive(athlete.get("icu_resting_hr")),
        },
    }


def _int_or_none(value):
    return int(round(value)) if isinstance(value, (int, float)) else None


def build_profile(conf: dict, thresholds: dict = None, body: dict = None,
                  athlete: dict = None) -> dict:
    """Baut das sport-getrennte Profil — tagesaktuell aus Intervals.icu.

    Gewicht, beide Rad-FTP, Lauf-Schwellen, VO2max, Max-HF und Alter kommen aus der
    API (`thresholds`/`athlete` aus `parse_athlete_settings`, `body` aus
    `fetch_body_metrics`). Aus den Einstellungen stammen nur noch VO2max, Max-HF und
    Alter — und auch die nur, wenn Intervals.icu keinen Wert hat. Fehlt ein Wert
    ganz, bleibt er leer: Eine erfundene Zahl wäre für die KI schlimmer als keine.
    """
    conf = conf or {}
    thresholds = thresholds or {}
    body = body or {}
    athlete = athlete or {}
    cyc_src = thresholds.get("cycling") or {}
    run_src = thresholds.get("running") or {}
    sources = {}

    def pick(key, *candidates):
        for value, source in candidates:
            if value:
                sources[key] = source
                return value
        return None

    weight = pick("weight", (body.get("weight_kg"), SOURCE_WELLNESS),
                  (athlete.get("weight_kg"), SOURCE_API))
    max_hr = pick("max_hr", (cyc_src.get("max_hr") or run_src.get("max_hr"), SOURCE_API),
                  (_to_int(conf.get("max_hr"), None), SOURCE_MANUAL))
    age = pick("age", (athlete.get("age"), SOURCE_API),
               (_to_int(conf.get("age"), None), SOURCE_MANUAL))
    vo2max = pick("vo2max", (body.get("vo2max"), SOURCE_WELLNESS),
                  (_to_float(conf.get("vo2max"), None), SOURCE_MANUAL))

    threshold_speed = run_src.get("threshold_speed")
    run_ftp = run_src.get("ftp")

    ZONE_KEYS = ("power_zones", "hr_zones", "pace_zones",
                 "power_zone_names", "hr_zone_names", "pace_zone_names", "sweet_spot_pct")

    def zones(source):
        return {k: source[k] for k in ZONE_KEYS if source.get(k)}

    common = {"weight_kg": weight, "max_hr": _int_or_none(max_hr), "age": _int_or_none(age)}
    return {
        "cycling": {
            "ftp": _int_or_none(cyc_src.get("ftp")),
            "ftp_outdoor": _int_or_none(cyc_src.get("ftp_outdoor")),
            "ftp_indoor": _int_or_none(cyc_src.get("ftp_indoor")),
            "w_prime": _int_or_none(cyc_src.get("w_prime")),
            "p_max": _int_or_none(cyc_src.get("p_max")),
            "vo2max": vo2max,
            "lthr": _int_or_none(cyc_src.get("lthr")),
            **common,
            **zones(cyc_src),
        },
        "running": {
            "run_ftp": _int_or_none(run_ftp),
            "threshold_speed": threshold_speed,
            "threshold_pace_sec_per_km": analysis.speed_to_pace(threshold_speed),
            "lthr": _int_or_none(run_src.get("lthr")),
            **common,
            **zones(run_src),
        },
        "body": {k: v for k, v in body.items() if v is not None},
        "sources": sources,
    }


class IntervalsApiService:
    def __init__(self):
        self._session = None
        self._session_key = None
        self._profile_cache = {}
        # Letzter Fehler beim Wellness-Abruf (None = ok). Der Export läuft ohne
        # Wellness weiter, die Oberfläche soll das aber sagen können.
        self.wellness_error = None

    # --- Session & Profil ---

    def create_session(self, api_key: str) -> requests.Session:
        """Liefert eine Session mit Basic-Auth; bestehende Sessions werden wiederverwendet."""
        key = (api_key or "").strip()
        if self._session is not None and self._session_key == key:
            return self._session

        if self._session is not None:
            self._session.close()

        session = requests.Session()
        session.auth = HTTPBasicAuth("API_KEY", key)
        self._session = session
        self._session_key = key
        self._profile_cache = {}
        return session

    def get_athlete_profile(self, session: requests.Session, log_cb=None, force_refresh: bool = False) -> dict:
        """Liest Athleten-Stammdaten & Schwellen (Rad & Lauf) aus /athlete/0 aus."""
        if not force_refresh and self._profile_cache:
            return self._profile_cache

        data = self.fetch_with_retry(session, f"{API_BASE}/athlete/0", log_cb=log_cb)
        if not data or not data.get("id"):
            raise IntervalsApiError("Athleten-Daten konnten nicht abgerufen werden.")

        parsed = parse_athlete_settings(data)
        self._profile_cache = {
            "athlete_id": data.get("id"),
            "athlete_name": data.get("name", ""),
            "thresholds": parsed["thresholds"],
            "athlete": parsed["athlete"],
            "raw": data,
        }
        return self._profile_cache

    def build_current_profile(self, session: requests.Session, conf: dict,
                              log_cb=None) -> dict:
        """Profil für einen Export: Schwellen, Körperwerte und Rückfälle in einem Schritt.

        Holt das Athletenprofil **neu** statt aus dem Sitzungscache — eine FTP, die
        heute Morgen in Intervals.icu geändert wurde, soll im nächsten Export stehen.
        """
        prof = self.get_athlete_profile(session, log_cb=log_cb, force_refresh=True)
        body = self.fetch_body_metrics(session, prof["athlete_id"], log_cb=log_cb)
        return build_profile(conf, prof.get("thresholds"), body, prof.get("athlete"))

    # --- Netzwerk ---

    def fetch_with_retry(self, session: requests.Session, url: str, params: dict = None,
                         max_retries: int = 4, log_cb=None):
        """Führt einen API-Aufruf mit Retry bei Rate-Limits und Netzwerkfehlern durch."""
        last_error = None

        for attempt in range(max_retries):
            try:
                res = session.get(url, params=params, timeout=REQUEST_TIMEOUT)

                if res.status_code == 429:
                    wait_time = self._retry_after_seconds(res, attempt)
                    if log_cb:
                        log_cb(f"Rate-Limit erreicht. Warte {wait_time}s...")
                    time.sleep(wait_time)
                    last_error = IntervalsApiError(_message_for_status(429), 429)
                    continue

                if 400 <= res.status_code < 500:
                    raise IntervalsApiError(_message_for_status(res.status_code), res.status_code)

                res.raise_for_status()
                return res.json()

            except IntervalsApiError:
                raise
            except ValueError as ex:
                raise IntervalsApiError(f"Unlesbare Antwort von Intervals.icu: {ex}")
            except requests.exceptions.RequestException as ex:
                last_error = ex
                if attempt == max_retries - 1:
                    break
                time.sleep(2)

        raise IntervalsApiError(friendly_error(last_error) if last_error else
                                "Intervals.icu antwortet nicht.")

    @staticmethod
    def _retry_after_seconds(response, attempt: int) -> int:
        default = (attempt + 1) * 5
        try:
            return max(1, min(60, int(response.headers.get("Retry-After", default))))
        except (TypeError, ValueError):
            return default

    # --- Datenabruf ---

    def fetch_recent_activities(self, session: requests.Session, athlete_id: str,
                                count: int = 5, log_cb=None) -> list:
        """Holt die letzten N relevanten Aktivitäten (Rad & Lauf)."""
        days_back = 45 if count <= 5 else 90
        oldest_iso = (datetime.now() - timedelta(days=days_back)).strftime("%Y-%m-%dT00:00:00")

        activities = self.fetch_with_retry(session, f"{API_BASE}/athlete/{athlete_id}/activities",
                                            params={"oldest": oldest_iso}, log_cb=log_cb)
        if not activities or not isinstance(activities, list):
            return []

        valid_acts = [a for a in activities if a.get("type") in VALID_ACTIVITY_TYPES]
        valid_acts.sort(key=lambda x: x.get("start_date_local", ""), reverse=True)
        return valid_acts[:count]

    def fetch_activities_since(self, session: requests.Session, athlete_id: str,
                               days_back: int, log_cb=None) -> list:
        """Holt alle relevanten Aktivitäten der letzten `days_back` Tage."""
        oldest_iso = (datetime.now() - timedelta(days=days_back)).strftime("%Y-%m-%dT00:00:00")
        activities = self.fetch_with_retry(session, f"{API_BASE}/athlete/{athlete_id}/activities",
                                            params={"oldest": oldest_iso}, log_cb=log_cb)
        if not isinstance(activities, list):
            return []
        return [a for a in activities if a.get("type") in VALID_ACTIVITY_TYPES]

    def fetch_activities_between(self, session: requests.Session, athlete_id: str,
                                 oldest_date: str, newest_date: str, log_cb=None) -> list:
        """Alle relevanten Aktivitäten zwischen zwei ISO-Tagen (beide eingeschlossen)."""
        activities = self.fetch_with_retry(session, f"{API_BASE}/athlete/{athlete_id}/activities",
                                           params={"oldest": f"{oldest_date}T00:00:00",
                                                   "newest": f"{newest_date}T23:59:59"},
                                           log_cb=log_cb)
        if not isinstance(activities, list):
            return []
        return [a for a in activities if a.get("type") in VALID_ACTIVITY_TYPES]

    def fetch_wellness_map(self, session: requests.Session, athlete_id: str, oldest_date: str,
                           newest_date: str, log_cb=None) -> dict:
        """Holt tägliche Garmin-/Wellness-Daten.

        Ein Fehler bricht den Export nicht ab, wird aber in `wellness_error`
        festgehalten, damit die Abschlussmeldung ihn nennen kann.
        """
        self.wellness_error = None
        try:
            records = self.fetch_with_retry(session, f"{API_BASE}/athlete/{athlete_id}/wellness",
                                            params={"oldest": oldest_date, "newest": newest_date},
                                            log_cb=log_cb)
        except Exception as ex:
            self.wellness_error = friendly_error(ex)
            if log_cb:
                log_cb(f"Wellness-Abruf übersprungen: {self.wellness_error}")
            return {}

        if not isinstance(records, list):
            return {}

        wellness_map = {}
        for rec in records:
            if not isinstance(rec, dict):
                continue
            date = rec.get("id")
            if not date:
                continue
            compact = analysis.extract_wellness(rec)
            if compact:
                wellness_map[str(date)] = compact
        return wellness_map

    def fetch_body_metrics(self, session: requests.Session, athlete_id: str,
                           days: int = BODY_METRICS_DAYS, today: date = None, log_cb=None) -> dict:
        """Tagesaktuelle Körperwerte (Gewicht, Körperfett, Trend, VO2max) aus Wellness.

        Ein Fehler bricht den Export nicht ab: Dann fehlen die Werte im Bericht, und
        `build_profile` greift auf das Gewicht aus dem Athletenprofil zurück.
        """
        today = today or date.today()
        wellness = self.fetch_wellness_map(session, athlete_id,
                                           (today - timedelta(days=days)).isoformat(),
                                           today.isoformat(), log_cb=log_cb)
        return analysis.summarize_body_metrics(wellness, today)

    def fetch_planned_events(self, session: requests.Session, athlete_id: str, oldest_date: str,
                             newest_date: str, log_cb=None) -> list:
        """Holt die Kalendereinträge (geplante Workouts, Rennen, Notizen) eines Zeitraums.

        `resolve=true` lässt Intervals.icu die Prozentziele der Workouts zusätzlich in
        absolute Werte auflösen (`_power`, `_hr`). Fehler werden bewusst geworfen: Der
        Aufrufer entscheidet, ob ein fehlender Plan den Export abbricht.
        """
        events = self.fetch_with_retry(session, f"{API_BASE}/athlete/{athlete_id}/events",
                                       params={"oldest": oldest_date, "newest": newest_date,
                                               "resolve": "true"},
                                       log_cb=log_cb)
        return events if isinstance(events, list) else []

    # --- Tiefen-Analyse ---

    def _analyze_streams(self, session: requests.Session, act_id: str, ftp: int, sport="cycling",
                         threshold_speed=None, log_cb=None):
        """Leitet aus den sekündlichen Streams Kennzahlen ab (Power oder Pace).

        Gibt None zurück, wenn die Einheit nachweislich keine Streams hat (404/422)
        oder keine auswertbaren. Vorübergehende Fehler (Netz, 5xx, 429) werden
        **weitergereicht**: Der Aufrufer kennzeichnet die Einheit dann als
        unvollständig, damit ein späterer Lauf die Tiefenanalyse nachholt.
        """
        types = "watts,heartrate,cadence,time"
        if sport == "running":
            types += ",velocity_smooth"

        try:
            streams = self.fetch_with_retry(session, f"{API_BASE}/activity/{act_id}/streams",
                                            params={"types": types}, log_cb=log_cb)
        except Exception as ex:
            if is_permanent_absence(ex):
                return None
            if log_cb:
                log_cb(f"Stream-Abruf für {act_id} fehlgeschlagen: {friendly_error(ex)}")
            raise

        if not isinstance(streams, list):
            return None

        stream_map = {s.get("type"): s.get("data") for s in streams if isinstance(s, dict)}
        watts = stream_map.get("watts")
        hr = stream_map.get("heartrate")
        cadence = stream_map.get("cadence")

        if watts and isinstance(watts, list):
            result = {}
            power_curve = self._fetch_power_curve(session, act_id, watts, log_cb=log_cb)
            if power_curve:
                result["power_curve"] = power_curve
            result["detected_efforts"] = analysis.detect_efforts(watts, hr, ftp, cadence=cadence)
            result["power_timeseries"] = analysis.downsample_series(watts, hr)
            result["power_distribution"] = analysis.power_histogram(watts)

            coasting = analysis.compute_coasting_stats(watts)
            if coasting:
                result["coasting_stats"] = coasting
            pacing_segs = analysis.compute_pacing_segments(watts, hr, cadence)
            if pacing_segs:
                result["pacing_segments"] = pacing_segs

            speed = stream_map.get("velocity_smooth")
            if sport == "running" and speed and isinstance(speed, list):
                pace_curve = analysis.compute_pace_curve(speed)
                if pace_curve:
                    result["pace_curve"] = pace_curve
                result["pace_distribution"] = analysis.pace_histogram(speed)
            return result

        speed = stream_map.get("velocity_smooth")
        if sport == "running" and speed and isinstance(speed, list):
            result = {"analysis_basis": "pace"}
            pace_curve = analysis.compute_pace_curve(speed)
            if pace_curve:
                result["pace_curve"] = pace_curve
            result["detected_efforts"] = analysis.detect_pace_efforts(speed, hr, threshold_speed)
            result["pace_timeseries"] = analysis.downsample_pace_series(speed, hr)
            result["pace_distribution"] = analysis.pace_histogram(speed)
            return result

        return None

    def _fetch_power_curve(self, session: requests.Session, act_id: str, watts: list, log_cb=None) -> dict:
        try:
            curve = self.fetch_power_curve_only(session, act_id, log_cb=log_cb)
        except Exception:
            # Die Streams liegen bereits vor — daraus ist die Kurve genauso gut.
            curve = {}
        return curve or analysis.compute_power_curve(watts)

    def fetch_power_curve_only(self, session: requests.Session, act_id: str, log_cb=None) -> dict:
        """Bestwerte-Kurve einer Einheit.

        Liefert `{}`, wenn die Einheit nachweislich keine hat (404/422 oder leere
        Antwort). Vorübergehende Fehler werden geworfen — sonst markierte der
        Nachlauf nach einem WLAN-Aussetzer Einheiten dauerhaft als „ohne Kurve".
        """
        try:
            pc = self.fetch_with_retry(session, f"{API_BASE}/activity/{act_id}/power-curve",
                                       log_cb=log_cb)
        except Exception as ex:
            if is_permanent_absence(ex):
                return {}
            raise
        return analysis.power_curve_from_response(pc)

    def fetch_hrv_summary(self, session: requests.Session, act_id: str, activity: dict,
                          log_cb=None) -> dict:
        """DFA α1 und Atemfrequenz einer Einheit (ein Zusatzabruf, nur wenn `stream_types`
        sie ausweist). Zusatzwerte: Fehler führen zu `{}`, die Einheit bleibt vollständig."""
        if not analysis.wants_hrv_streams(activity):
            return {}
        try:
            streams = self.fetch_with_retry(session, f"{API_BASE}/activity/{act_id}/streams",
                                            params={"types": analysis.HRV_STREAM_REQUEST},
                                            log_cb=log_cb)
        except Exception as ex:
            if log_cb and not is_permanent_absence(ex):
                log_cb(f"HRV-Streams für {act_id} nicht abrufbar: {friendly_error(ex)}")
            return {}
        return analysis.summarize_hrv_streams(streams)

    def process_single_activity(self, session: requests.Session, act: dict, wellness_map: dict,
                                do_deep, context: dict = None, profile: dict = None, log_cb=None) -> dict:
        """Verarbeitet eine einzelne Aktivität inkl. Details, Intervallen und Tiefen-Analyse."""
        act_id = act.get("id")
        details = self.fetch_with_retry(session, f"{API_BASE}/activity/{act_id}", log_cb=log_cb)
        intervals_res = self.fetch_with_retry(session, f"{API_BASE}/activity/{act_id}/intervals", log_cb=log_cb)

        raw_intervals = []
        if isinstance(intervals_res, dict):
            raw_intervals = intervals_res.get("icu_intervals", [])
        elif isinstance(intervals_res, list):
            raw_intervals = intervals_res

        if do_deep == "auto":
            do_deep = analysis.is_unstructured_outdoor(act, raw_intervals)

        sport = analysis.sport_of(act.get("type"))
        deep_analysis = None
        deep_missing = False
        if do_deep:
            # FTP der Einheit (drinnen/draussen, Stand am Trainingstag) statt einer
            # festen Profil-FTP — sonst erkennt die Effort-Suche auf der Rolle mit
            # der Outdoor-FTP zu wenige Belastungsspitzen.
            ftp = analysis.activity_ftp({**act, **(details or {})}, profile) or 0
            threshold_speed = ((profile or {}).get("running") or {}).get("threshold_speed") \
                if sport == "running" else None
            try:
                deep_analysis = self._analyze_streams(session, act_id, ftp, sport, threshold_speed,
                                                      log_cb=log_cb)
            except Exception:
                # Einheit trotzdem exportieren, aber als unvollständig kennzeichnen.
                deep_missing = True
        elif sport != "running":
            try:
                curve = self.fetch_power_curve_only(session, act_id, log_cb=log_cb)
            except Exception:
                curve = {}  # der Kurven-Nachlauf holt sie später
            if curve:
                deep_analysis = {"power_curve": curve}

        date_key = str(act.get("start_date_local", ""))[:10]
        wellness_for_date = wellness_map.get(date_key) if wellness_map else None

        ctx = None
        if context and (context.get("tags") or context.get("note", "").strip()):
            ctx = {"tags": context.get("tags", []), "note": context.get("note", "").strip()}

        hrv_summary = self.fetch_hrv_summary(session, act_id, {**act, **(details or {})},
                                             log_cb=log_cb)
        result = analysis.extract_metrics(act, details, raw_intervals,
                                          wellness_for_date=wellness_for_date,
                                          deep_analysis=deep_analysis,
                                          context_factors=ctx,
                                          hrv_summary=hrv_summary)
        if deep_missing:
            result[analysis.DEEP_MISSING_FLAG] = True
        elif do_deep:
            result[analysis.DEEP_DONE_FLAG] = True
        return result
