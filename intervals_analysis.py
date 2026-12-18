"""Reine, GUI-/netzfreie Auswerte-Logik für den Intervals.icu-Exporter.

Dieses Modul enthält ausschließlich pure Funktionen (keine Tkinter-/Netz-Abhängigkeit)
und ist damit ohne Display testbar. Die GUI (``intervalls_history_ai.py``) delegiert ihre
Extraktions-/Analyse-Schritte hierher.
"""

import math

# --- Aktivitäts-Filter & Outdoor-Analyse ---
# Outdoor-/unstrukturierte Typen, die typischerweise keine geplanten Intervalle haben
# und daher von der Stream-Tiefen-Analyse profitieren.
OUTDOOR_RIDE_TYPES = {"Ride", "GravelRide", "MountainBikeRide"}
RUN_TYPES = {"Run", "VirtualRun", "TrailRun"}
# Lauf-Outdoor-Typen, die (ohne geplante Intervalle) von der Tiefen-Analyse profitieren.
OUTDOOR_RUN_TYPES = {"Run", "TrailRun"}
VALID_ACTIVITY_TYPES = ({"Ride", "VirtualRide", "GravelRide", "MountainBikeRide", "Indoor"} | RUN_TYPES)

# --- Stream-Tiefen-Analyse (Outdoor & Workouts) ---
EFFORT_FTP_FRACTION = 0.88     # Anteil der FTP, ab dem ein "Effort" beginnt
EFFORT_MIN_DURATION_SEC = 20   # Mindestdauer eines Efforts (nur sustained Efforts)
EFFORT_GAP_TOLERANCE_SEC = 5   # kurze Einbrüche unter Schwelle überbrücken
EFFORT_MAX_COUNT = 30          # nur die signifikantesten Efforts behalten
# Erweiterte Bestwerte-Dauern von 5s bis 60min
POWER_CURVE_DURATIONS = [5, 15, 30, 60, 120, 180, 300, 600, 1200, 1800, 3600]
TIMESERIES_MAX_POINTS = 500    # Obergrenze für downgesampelte Zeitreihe
POWER_HISTOGRAM_BAND_W = 25    # Breite der Watt-Bänder im Verteilungs-Histogramm

# --- Lauf-Pace-Analyse (für Läufe OHNE Power-Stream) ---
# Anteil der Schwellen-Geschwindigkeit (m/s), ab dem ein Lauf-"Effort" zählt.
EFFORT_PACE_FRACTION = 0.90
PACE_HISTOGRAM_BAND_SEC = 15   # Breite der Pace-Bänder im Histogramm (sek/km)

# Vermerk an einer Einheit: Die Tiefenanalyse war angefordert, der Stream-Abruf
# scheiterte aber vorübergehend (Netz, 5xx, 429). Ein späterer Lauf holt sie nach.
DEEP_MISSING_FLAG = "deep_missing"
# Vermerk: Die Einheit wurde mit voller Tiefenanalyse verarbeitet (Streams
# abgefragt, auch wenn sie nichts Auswertbares enthielten).
DEEP_DONE_FLAG = "deep_complete"

# Verdichtetes Verlaufsprofil (Stützpunkte), das im Cache bleibt, wenn die
# Sekunden-Zeitreihe vor dem Ablegen entfernt wird.
SERIES_PROFILE_KEY = "series_profile"
SERIES_PROFILE_POINTS = 60

# Schlüssel der Stream-Auswertung, an denen eine Einheit mit voller Tiefe
# erkennbar ist (ältere Cache-Einträge tragen DEEP_DONE_FLAG noch nicht).
DEEP_STREAM_KEYS = ("pacing_segments", "detected_efforts", "power_distribution",
                    "pace_distribution", "power_timeseries", "pace_timeseries",
                    SERIES_PROFILE_KEY)

# Die EF-Änderung je Phase (W2) erst ab dieser Dauer ausweisen: In kurzen Einheiten
# besteht Phase 1 fast nur aus Einfahren.
PHASE_EF_MIN_DURATION_SEC = 20 * 60

# Detailarchiv: so viele Wochen umfasst es (Einstellung), Standard 12.
DETAIL_WEEKS_OPTIONS = (8, 12, 16)
DETAIL_WEEKS_DEFAULT = 12


def has_full_depth(act) -> bool:
    """Liegt die Einheit mit vollständiger Tiefenanalyse vor?"""
    if not isinstance(act, dict) or act.get(DEEP_MISSING_FLAG):
        return False
    if act.get(DEEP_DONE_FLAG):
        return True
    deep = act.get("deep_analysis") or {}
    return any(key in deep for key in DEEP_STREAM_KEYS)


def _is_num(val) -> bool:
    """Prüft auf eine gültige, endliche Zahl (int/float, kein bool, kein NaN/Inf)."""
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(val)


def sport_of(activity_type) -> str:
    """Grobe Sport-Kategorie für Profil-/Metrik-Trennung."""
    return "running" if activity_type in RUN_TYPES else "cycling"


def speed_to_pace(speed_ms) -> int:
    """Geschwindigkeit (m/s) → Pace (Sekunden pro km). None bei 0/ungültig."""
    if _is_num(speed_ms) and speed_ms > 0:
        return int(round(1000.0 / speed_ms))
    return None


def safe_cast(val, cast_type):
    if val is None or isinstance(val, bool):
        return None
    try:
        res = cast_type(val)
        if isinstance(res, float) and not math.isfinite(res):
            return None
        return res
    except (ValueError, TypeError, OverflowError):
        return None


def fmt_duration(secs: int) -> str:
    return f"{secs}s" if secs < 60 else f"{secs // 60}min"


def format_duration(secs) -> str:
    """Sekunden in lesbares Format: '1:15h' oder '45min'."""
    if not secs or secs <= 0:
        return "0min"
    m, s = divmod(int(secs), 60)
    h, m = divmod(m, 60)
    if h > 0:
        return f"{h}:{m:02d}h"
    return f"{m}min"


def format_time_offset(secs) -> str:
    """Sekunden in Zeit-Offset: '12:30' oder '1:15:20'."""
    if secs is None or secs < 0:
        return "00:00"
    m, s = divmod(int(secs), 60)
    h, m = divmod(m, 60)
    if h > 0:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def is_unstructured_outdoor(act: dict, raw_intervals: list) -> bool:
    """True für Outdoor-Einheiten (Rad ODER Lauf) ohne echte Intervallstruktur
    (Kandidat für die Stream-Tiefen-Analyse)."""
    if act.get("type") in OUTDOOR_RIDE_TYPES or act.get("type") in OUTDOOR_RUN_TYPES:
        return True
    work_laps = [lap for lap in (raw_intervals or [])
                 if isinstance(lap, dict) and str(lap.get("type", "")).upper() == "WORK"]
    # 0 oder 1 WORK-Lap = die ganze Fahrt als ein Block = keine geplanten Intervalle
    return len(work_laps) <= 1


def compute_power_curve(watts) -> dict:
    """Fallback: Mean-Max-Power je Dauer per Präfixsummen aus dem Watt-Stream."""
    nums = [w if (_is_num(w) and w >= 0) else 0 for w in watts]
    n = len(nums)
    prefix = [0] * (n + 1)
    for i, w in enumerate(nums):
        prefix[i + 1] = prefix[i] + w
    out = {}
    for d in POWER_CURVE_DURATIONS:
        if d > n:
            continue
        best = max(prefix[i + d] - prefix[i] for i in range(0, n - d + 1))
        out[fmt_duration(d)] = int(best / d)
    return out


def compute_coasting_stats(watts) -> dict:
    """Ermittelt aktive Tretzeit vs. Freilauf/Rollen (0 W) für Outdoor-Ausfahrten."""
    valid = [w for w in watts if _is_num(w) and w >= 0]
    if not valid:
        return None
    total = len(valid)
    coasting = sum(1 for w in valid if w == 0)
    pedaling = total - coasting
    return {
        "total_moving_sec": total,
        "pedaling_sec": pedaling,
        "coasting_sec": coasting,
        "pedaling_pct": round((pedaling / total) * 100.0, 1) if total else 0.0,
        "coasting_pct": round((coasting / total) * 100.0, 1) if total else 0.0
    }


def calculate_normalized_power(watts_list) -> int:
    """Berechnet die Normalized Power (NP) über rollenden 30s-Fenstern."""
    w_clean = [w if (_is_num(w) and w >= 0) else 0 for w in watts_list]
    n = len(w_clean)
    if n < 30:
        return int(round(sum(w_clean) / n)) if n > 0 else 0
    
    roll = []
    s = sum(w_clean[:30])
    roll.append(s / 30.0)
    for i in range(30, n):
        s += w_clean[i] - w_clean[i - 30]
        roll.append(s / 30.0)
        
    np_val = (sum(r ** 4 for r in roll) / len(roll)) ** 0.25
    return int(round(np_val))


def compute_pacing_segments(watts, hr=None, cadence=None, n_segments: int = 4) -> list:
    """Zerlegt eine Einheit in N gleichmäßige Phasen (z.B. 4 Quartile), um
    Pacing, Ermüdung und aerobe Entkopplung (Cardiac Drift) darzustellen."""
    if not watts or len(watts) < 240 or n_segments <= 0:  # Mindestens 4 Minuten
        return []
    
    n = len(watts)
    step = n // n_segments
    segments = []
    base_ef = None
    
    for i in range(n_segments):
        start = i * step
        end = n if i == n_segments - 1 else (i + 1) * step
        w_seg = [w for w in watts[start:end] if _is_num(w) and w >= 0]
        if not w_seg:
            continue
            
        avg_w = int(round(sum(w_seg) / len(w_seg)))
        np_w = calculate_normalized_power(watts[start:end])
        
        hr_seg = [h for h in (hr[start:end] if hr else []) if _is_num(h) and h > 0]
        avg_hr_exact = (sum(hr_seg) / len(hr_seg)) if hr_seg else None
        avg_hr = int(round(avg_hr_exact)) if avg_hr_exact is not None else None
        
        cad_seg = [c for c in (cadence[start:end] if cadence else []) if _is_num(c) and c > 0]
        avg_cad = int(round(sum(cad_seg) / len(cad_seg))) if cad_seg else None
        
        raw_ef = (np_w / avg_hr_exact) if (avg_hr_exact and np_w) else None
        ef = round(raw_ef, 2) if raw_ef is not None else None
        if i == 0 and raw_ef:
            base_ef = raw_ef
            
        decoupling_pct = None
        if i > 0 and base_ef and raw_ef is not None:
            # Positive Entkopplung = HF driftet nach oben / Effizienz sinkt
            decoupling_pct = round(((base_ef - raw_ef) / base_ef) * 100.0, 1)
            
        pct_start = (i * 100) // n_segments
        pct_end = ((i + 1) * 100) // n_segments
        segments.append({
            "phase": f"Phase {i+1} ({pct_start}-{pct_end}%)",
            "start_offset_sec": start,
            "duration_sec": end - start,
            "avg_power": avg_w,
            "norm_power": np_w,
            "avg_hr": avg_hr,
            "avg_cadence": avg_cad,
            "efficiency_factor": ef,
            "decoupling_pct": decoupling_pct
        })
    return segments


def _append_effort(efforts, watts, hr, start, end, ftp=None, cadence=None):
    seg = [w for w in watts[start:end + 1] if _is_num(w) and w >= 0]
    duration = end - start + 1
    if duration < EFFORT_MIN_DURATION_SEC or not seg:
        return
    hr_seg = [h for h in hr[start:end + 1] if _is_num(h) and h > 0] if hr else []
    cad_seg = [c for c in cadence[start:end + 1] if _is_num(c) and c > 0] if cadence else []
    
    avg_power = int(sum(seg) / len(seg))
    intensity_pct = round((avg_power / ftp) * 100.0, 1) if (ftp and ftp > 0) else None
    
    efforts.append({
        "start_offset_sec": int(start),
        "duration_sec": int(duration),
        "avg_power": avg_power,
        "max_power": int(max(seg)),
        "intensity_pct": intensity_pct,
        "avg_hr": int(sum(hr_seg) / len(hr_seg)) if hr_seg else None,
        "max_hr": int(max(hr_seg)) if hr_seg else None,
        "avg_cadence": int(sum(cad_seg) / len(cad_seg)) if cad_seg else None
    })


def detect_efforts(watts, hr, ftp: int, cadence=None) -> list:
    """Erkennt zusammenhängende Belastungsspitzen oberhalb eines relativen Schwellwerts
    als synthetische Intervalle. Kurze Einbrüche werden überbrückt.

    Ohne FTP gibt es keinen Bezug: Mit Schwelle 0 wäre die ganze Fahrt ein einziger
    „Effort" — dann lieber keine Liste als eine irreführende."""
    if not ftp or ftp <= 0:
        return []
    threshold = ftp * EFFORT_FTP_FRACTION
    efforts = []
    n = len(watts)
    start = None
    gap = 0
    for i in range(n):
        w = watts[i] if (_is_num(watts[i]) and watts[i] >= 0) else None
        above = w is not None and w >= threshold
        if above:
            if start is None:
                start = i
            gap = 0
        elif start is not None:
            gap += 1
            if gap > EFFORT_GAP_TOLERANCE_SEC:
                _append_effort(efforts, watts, hr, start, i - gap, ftp=ftp, cadence=cadence)
                start = None
                gap = 0
    if start is not None:
        _append_effort(efforts, watts, hr, start, n - 1, ftp=ftp, cadence=cadence)

    # Bei sehr vielen Efforts nur die signifikantesten behalten (avg_power × Dauer),
    # danach wieder chronologisch ordnen.
    if len(efforts) > EFFORT_MAX_COUNT:
        efforts.sort(key=lambda e: e["avg_power"] * e["duration_sec"], reverse=True)
        efforts = efforts[:EFFORT_MAX_COUNT]
        efforts.sort(key=lambda e: e["start_offset_sec"])
    return efforts


def downsample_series(watts, hr) -> list:
    """Mittelt Watt/HF auf Buckets, sodass die Punktzahl TIMESERIES_MAX_POINTS nicht
    überschreitet (gibt der KI den Verlauf ohne Roh-Datenflut)."""
    n = len(watts)
    bucket = 30
    while n / bucket > TIMESERIES_MAX_POINTS:
        bucket += 30
    series = []
    for start in range(0, n, bucket):
        wseg = [w for w in watts[start:start + bucket] if _is_num(w) and w >= 0]
        if not wseg:
            continue
        point = {"t_min": round(start / 60.0, 1), "avg_w": int(sum(wseg) / len(wseg))}
        if hr:
            hseg = [h for h in hr[start:start + bucket] if _is_num(h) and h > 0]
            if hseg:
                point["avg_hr"] = int(sum(hseg) / len(hseg))
        series.append(point)
    return series


def power_histogram(watts) -> dict:
    """Sekunden je Watt-Band (Belastungsstruktur: gleichmäßig vs. stochastisch)."""
    band = POWER_HISTOGRAM_BAND_W
    hist = {}
    for w in watts:
        if not (_is_num(w) and w >= 0):
            continue
        low = int(w // band) * band
        key = f"{low}-{low + band}"
        hist[key] = hist.get(key, 0) + 1
    return dict(sorted(hist.items(), key=lambda kv: int(kv[0].split("-")[0])))


# --------------------------------------------------------------------------
# Lauf-Pace-Analyse (für Läufe OHNE Power-Stream, auf Basis von velocity_smooth m/s)
# --------------------------------------------------------------------------
def _append_pace_effort(efforts, speed, hr, start, end, threshold_speed=None):
    seg = [s for s in speed[start:end + 1] if _is_num(s) and s > 0]
    duration = end - start + 1
    if duration < EFFORT_MIN_DURATION_SEC or not seg:
        return
    hr_seg = [h for h in hr[start:end + 1] if _is_num(h) and h > 0] if hr else []
    avg_speed = sum(seg) / len(seg)
    intensity_pct = round((avg_speed / threshold_speed) * 100.0, 1) if (threshold_speed and threshold_speed > 0) else None
    
    efforts.append({
        "start_offset_sec": int(start),
        "duration_sec": int(duration),
        "avg_pace_sec_per_km": speed_to_pace(avg_speed),
        "best_pace_sec_per_km": speed_to_pace(max(seg)),
        "intensity_pct": intensity_pct,
        "avg_hr": int(sum(hr_seg) / len(hr_seg)) if hr_seg else None,
        "max_hr": int(max(hr_seg)) if hr_seg else None
    })


def detect_pace_efforts(speed, hr, threshold_speed: float) -> list:
    """Wie detect_efforts, aber auf Geschwindigkeit (m/s): Effort = schneller als
    EFFORT_PACE_FRACTION × Schwellen-Geschwindigkeit. Kurze Einbrüche werden überbrückt."""
    if not threshold_speed or threshold_speed <= 0:
        return []
    threshold = threshold_speed * EFFORT_PACE_FRACTION
    efforts = []
    n = len(speed)
    start = None
    gap = 0
    for i in range(n):
        s = speed[i] if (_is_num(speed[i]) and speed[i] >= 0) else None
        above = s is not None and s >= threshold
        if above:
            if start is None:
                start = i
            gap = 0
        elif start is not None:
            gap += 1
            if gap > EFFORT_GAP_TOLERANCE_SEC:
                _append_pace_effort(efforts, speed, hr, start, i - gap, threshold_speed=threshold_speed)
                start = None
                gap = 0
    if start is not None:
        _append_pace_effort(efforts, speed, hr, start, n - 1, threshold_speed=threshold_speed)

    # Signifikanteste Efforts behalten: Geschwindigkeit × Dauer (= zurückgelegte schnelle Strecke).
    if len(efforts) > EFFORT_MAX_COUNT:
        efforts.sort(key=lambda e: (e["duration_sec"] / max(e["avg_pace_sec_per_km"] or 1, 1)), reverse=True)
        efforts = efforts[:EFFORT_MAX_COUNT]
        efforts.sort(key=lambda e: e["start_offset_sec"])
    return efforts


def compute_pace_curve(speed) -> dict:
    """Fallback: beste (schnellste) Durchschnitts-Pace je Standard-Dauer aus dem
    Geschwindigkeits-Stream (m/s) per Präfixsummen → Pace in sek/km."""
    nums = [s if (_is_num(s) and s > 0) else 0 for s in speed]
    n = len(nums)
    prefix = [0.0] * (n + 1)
    for i, s in enumerate(nums):
        prefix[i + 1] = prefix[i] + s
    out = {}
    for d in POWER_CURVE_DURATIONS:
        if d > n:
            continue
        best_speed = max(prefix[i + d] - prefix[i] for i in range(0, n - d + 1)) / d
        pace = speed_to_pace(best_speed)
        if pace is not None:
            out[fmt_duration(d)] = pace
    return out


def downsample_pace_series(speed, hr) -> list:
    """Wie downsample_series, aber gibt Pace (sek/km) je Bucket aus."""
    n = len(speed)
    bucket = 30
    while n / bucket > TIMESERIES_MAX_POINTS:
        bucket += 30
    series = []
    for start in range(0, n, bucket):
        sseg = [s for s in speed[start:start + bucket] if _is_num(s) and s > 0]
        if not sseg:
            continue
        point = {"t_min": round(start / 60.0, 1), "pace_sec_per_km": speed_to_pace(sum(sseg) / len(sseg))}
        if hr:
            hseg = [h for h in hr[start:start + bucket] if _is_num(h) and h > 0]
            if hseg:
                point["avg_hr"] = int(sum(hseg) / len(hseg))
        series.append(point)
    return series


def pace_histogram(speed) -> dict:
    """Sekunden je Pace-Band (sek/km) — zeigt, wie gleichmäßig/variabel gelaufen wurde."""
    band = PACE_HISTOGRAM_BAND_SEC
    hist = {}
    for s in speed:
        pace = speed_to_pace(s)
        if pace is None:
            continue
        low = int(pace // band) * band
        key = f"{low}-{low + band}"
        hist[key] = hist.get(key, 0) + 1
    return dict(sorted(hist.items(), key=lambda kv: int(kv[0].split("-")[0])))


def extract_wellness(rec: dict) -> dict:
    """Reduziert einen Wellness-Tages-Record auf die für die KI relevanten, gefüllten Felder."""
    def num(val, cast=float):
        if val is None or val == "" or isinstance(val, bool):
            return None
        try:
            res = cast(val)
            if isinstance(res, float) and not math.isfinite(res):
                return None
            return res
        except (ValueError, TypeError, OverflowError):
            return None

    out = {}
    def put(key, val):
        if val is not None:
            out[key] = val

    sleep_secs = num(rec.get("sleepSecs"), int)
    put("sleep_hours", round(sleep_secs / 3600.0, 2) if (sleep_secs is not None and sleep_secs >= 0) else None)
    put("sleep_score", num(rec.get("sleepScore"), int))
    put("sleep_quality", num(rec.get("sleepQuality"), int))
    put("avg_sleeping_hr", num(rec.get("avgSleepingHR"), int))
    put("resting_hr", num(rec.get("restingHR"), int))
    put("hrv", num(rec.get("hrv"), float))
    put("hrv_sdnn", num(rec.get("hrvSDNN"), float))
    put("spO2", num(rec.get("spO2"), float))
    put("vo2max", num(rec.get("vo2max"), float))
    put("stress", num(rec.get("stress"), float))
    put("readiness", num(rec.get("readiness"), float))
    put("steps", num(rec.get("steps"), int))
    put("weight_kg", num(rec.get("weight"), float))
    # Körperfett misst nur die Waage. Der Withings-Sync füllt Tage ohne Wiegen mit
    # dem letzten Gewicht auf, nicht aber das Körperfett — es markiert damit die
    # tatsächlich gewogenen Tage.
    put("body_fat_pct", num(rec.get("bodyFat"), float))
    put("soreness", num(rec.get("soreness"), int))
    put("fatigue", num(rec.get("fatigue"), int))
    put("mood", num(rec.get("mood"), int))
    put("motivation", num(rec.get("motivation"), int))
    put("injury", num(rec.get("injury"), int))

    ctl = num(rec.get("ctl"), float)
    atl = num(rec.get("atl"), float)
    put("ctl_fitness", round(ctl, 1) if ctl is not None else None)
    put("atl_fatigue", round(atl, 1) if atl is not None else None)
    if ctl is not None and atl is not None:
        out["form_tsb"] = round(ctl - atl, 1)
    put("ramp_rate", num(rec.get("rampRate"), float))
    
    # Subjektive Notizen im Wellness-Tageslog
    comments = str(rec.get("comments") or "").strip()
    if comments:
        out["comments"] = comments
        
    return out


# Befinden aus der Readiness-App (intervals.icu-Wellness, 1–4, 1 = bestens), Wörter wie dort.
# sleepQuality ist der Schlafscore der Uhr und gehört nicht dazu.
BEFINDEN_FIELDS = (
    ("fatigue", "Müdigkeit", ("frisch", "normal", "müde", "erschöpft")),
    ("soreness", "Muskelkater", ("keiner", "leicht", "deutlich", "stark")),
    ("stress", "Stress", ("kaum", "normal", "hoch", "sehr hoch")),
    ("mood", "Stimmung", ("sehr gut", "gut", "mäßig", "schlecht")),
    ("motivation", "Motivation", ("sehr hoch", "hoch", "mittel", "gering")),
    ("injury", "Beschwerden", ("keine", "leicht", "deutlich", "verletzt")),
)


def befinden_text(field: str, value) -> str:
    """„2 – normal“: Wert und Wort; alles außerhalb von 1–4 nur als Rohwert."""
    words = next((w for key, _label, w in BEFINDEN_FIELDS if key == field), None)
    if (words and isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value) and value == int(value) and 1 <= value <= 4):
        return f"{int(value)} – {words[int(value) - 1]}"
    return str(value)


def fmt_number(value, spec: str = ".1f", suffix: str = "", empty: str = "-") -> str:
    """Zahl formatieren; None, NaN und ±Unendlich werden zu „-“ (früher „-inf%“)."""
    if not _is_num(value) or not math.isfinite(float(value)):
        return empty
    return f"{value:{spec}}{suffix}"


def parse_zone_times(raw_zones) -> dict:
    """Parst Zonenzeiten aus der Intervals.icu API.
    Unterstützt sowohl List of Dicts [{'id': 'Z1', 'secs': 100}, ...]
    als auch List of Integers [100, 200, 300, ...] (Z1, Z2, Z3, ...)."""
    if not isinstance(raw_zones, list):
        return {}
    out = {}
    for idx, item in enumerate(raw_zones):
        if isinstance(item, dict):
            zid = str(item.get("id") or f"Z{idx + 1}")
            secs = safe_cast(item.get("secs"), int)
            if secs is not None:
                out[zid] = secs
        elif isinstance(item, (int, float)):
            out[f"Z{idx + 1}"] = int(round(item))
    return out


# Grenzwert, ab dem intervals.icu „unbegrenzt" meint statt eines echten Wertes.
# Die oberste Zone wird stets als 999 (bzw. 999.0) geliefert.
ZONE_OPEN_END_SENTINEL = 999

# Überlappende Sammelbänder in icu_zone_times. „SS" (Sweetspot) liegt innerhalb von
# Z3/Z4 und ist keine eigene Stufe — wird es mitgezählt, ergeben die Anteile in Summe
# mehr als 100 %.
OVERLAPPING_ZONE_IDS = {"SS"}


def exclusive_zone_times(zones: dict) -> dict:
    """Nur die sich gegenseitig ausschliessenden Zonen — Basis für Prozentanteile.

    `icu_zone_times` enthält neben Z1–Z7 auch „SS" (Sweetspot). Dieses Band liegt
    innerhalb von Z3/Z4 und ist keine eigene Stufe: Bei einer Ausfahrt mit 7.911 s
    Fahrzeit ergaben Z1–Z7 zusammen 7.905 s, SS zusätzlich 187 s. Wird SS
    mitgerechnet, summieren sich die Anteile auf über 100 %.
    """
    return {zone_id: secs for zone_id, secs in (zones or {}).items()
            if str(zone_id).upper() not in OVERLAPPING_ZONE_IDS}


def overlapping_zone_times(zones: dict) -> dict:
    """Die Sammelbänder (etwa Sweetspot) — separat ausweisbar, nicht anteilig."""
    return {zone_id: secs for zone_id, secs in (zones or {}).items()
            if str(zone_id).upper() in OVERLAPPING_ZONE_IDS}


def parse_zone_definitions(raw_zones, names=None, reference=None) -> dict:
    """Wandelt Zonengrenzen in absolute Werte um.

    Intervals.icu liefert die Grenzen je nach Art unterschiedlich:

    * ``power_zones`` als **Prozent der FTP** — ``[55, 75, 90, 105, 120, 150, 999]``
      bedeutet bei FTP 295 also Z1 bis 162 W, Z2 von 162 bis 221 W.
    * ``pace_zones`` als **Prozent der Schwellen-Geschwindigkeit**.
    * ``hr_zones`` bereits **absolut in Schlägen pro Minute**.

    ``reference`` ist der Bezugswert (FTP bzw. Schwellen-Geschwindigkeit). Fehlt er,
    werden Prozentwerte **nicht** umgerechnet, sondern die Zone bleibt ohne
    Bereichsangabe — lieber keine Angabe als eine falsche.

    Gibt ``{"Z1": (min, max), ...}`` zurück; ``max=None`` bedeutet nach oben offen.
    """
    if not isinstance(raw_zones, list) or not raw_zones:
        return {}

    labels = names if isinstance(names, list) and len(names) == len(raw_zones) else None
    bounds = {}
    lower = 0.0

    for idx, item in enumerate(raw_zones):
        zone_id = f"Z{idx + 1}"

        if isinstance(item, dict):
            z_min = safe_cast(item.get("min", item.get("from")), float)
            z_max = safe_cast(item.get("max", item.get("to")), float)
            zone_id = str(item.get("id") or zone_id)
            if z_min is None and z_max is None:
                continue
            upper = None if (z_max is not None and z_max >= ZONE_OPEN_END_SENTINEL) else z_max
            bounds[zone_id] = (z_min if z_min is not None else lower, upper,
                               str(labels[idx]) if labels else None)
            if z_max is not None:
                lower = z_max
            continue

        if not isinstance(item, (int, float)):
            continue

        name = str(labels[idx]) if labels else None
        # Auch die Untergrenze muss umgerechnet werden, sonst mischt die oberste,
        # nach oben offene Zone einen Prozentwert unter die Absolutangaben.
        lower_abs = (lower / 100.0 * reference) if (reference is not None and lower) else lower

        if item >= ZONE_OPEN_END_SENTINEL:
            # Oberste Zone: nach oben offen, kein Zahlenwert.
            bounds[zone_id] = (lower_abs, None, name)
            continue

        value = float(item)
        upper = (value / 100.0 * reference) if reference is not None else value

        bounds[zone_id] = (lower_abs, upper, name)
        lower = value

    return bounds


def zone_bounds_from_activity(activity_data: dict, sport: str = "cycling") -> dict:
    """Zonengrenzen einer Aktivität — bevorzugt aus der Aktivität selbst.

    Jede Aktivität trägt ``icu_power_zones`` und ``icu_hr_zones`` mit den Werten, die
    **zum Zeitpunkt der Einheit** galten. Das ist genauer als das heutige Profil, in
    dem sich FTP oder Schwellen inzwischen geändert haben können.
    """
    ftp = safe_cast(activity_data.get("icu_ftp") or activity_data.get("ftp"), float)
    threshold_speed = safe_cast(activity_data.get("threshold_pace"), float)

    # Leistungs- und Pace-Zonen sind Prozentwerte: ohne Bezugswert keine Grenzen,
    # sonst erschienen „55–75 %“ als „55–75 W“ (wie im Trainingsplan gelöst).
    return {
        "power": (parse_zone_definitions(activity_data.get("icu_power_zones"),
                                         activity_data.get("power_zone_names"), ftp)
                  if ftp else {}),
        "hr": parse_zone_definitions(activity_data.get("icu_hr_zones"),
                                     activity_data.get("hr_zone_names")),
        "pace": (parse_zone_definitions(activity_data.get("pace_zones"),
                                        activity_data.get("pace_zone_names"), threshold_speed)
                 if threshold_speed else {}),
    }


def format_zone_range(bounds: dict, zone_id: str, unit: str = "W") -> str:
    """Formatiert eine Zonengrenze als „162–221 W"; leer, wenn unbekannt."""
    entry = (bounds or {}).get(zone_id)
    if not entry:
        return ""

    low, high = entry[0], entry[1]
    if unit == "s/km":
        # Pace-Zonen kommen als Geschwindigkeit; schneller = kleinere Zeit.
        low_p = speed_to_pace(high) if high else None
        high_p = speed_to_pace(low) if low else None
        if low_p and high_p:
            return f"{low_p // 60}:{low_p % 60:02d}–{high_p // 60}:{high_p % 60:02d}/km"
        if high_p:
            return f"langsamer als {high_p // 60}:{high_p % 60:02d}/km"
        if low_p:
            return f"schneller als {low_p // 60}:{low_p % 60:02d}/km"
        return ""

    if high is None:
        return f"ab {low:.0f} {unit}" if low else ""
    if not low:
        return f"bis {high:.0f} {unit}"
    return f"{low:.0f}–{high:.0f} {unit}"


def apply_zone_names(bounds: dict, names) -> dict:
    """Ergänzt Zonengrenzen um die Namen aus dem Athletenprofil.

    Die Grenzen stehen in jeder Aktivität (`icu_power_zones`), die sprechenden Namen
    („Threshold", „VO2 Max") jedoch nur in den `sportSettings`. Beides wird hier
    zusammengeführt.
    """
    if not bounds or not isinstance(names, list):
        return bounds or {}

    merged = {}
    for idx, (zone_id, entry) in enumerate(bounds.items()):
        name = entry[2] if len(entry) > 2 and entry[2] else (
            str(names[idx]) if idx < len(names) else None)
        merged[zone_id] = (entry[0], entry[1], name)
    return merged


def zone_label(bounds: dict, zone_id: str) -> str:
    """Ergänzt die Zonen-Kennung um den Namen aus der API („Z4 Threshold")."""
    entry = (bounds or {}).get(zone_id)
    name = entry[2] if entry and len(entry) > 2 else None
    return f"{zone_id} {name}" if name else zone_id


def _is_indoor(act: dict) -> bool:
    """Rolle/virtuelle Fahrt? Maßgeblich ist `trainer`, sonst der Aktivitätstyp."""
    sm = act.get("session_metrics") or {}
    trainer = sm.get("trainer") if sm.get("trainer") is not None else act.get("trainer")
    return trainer is True or act.get("type") in ("VirtualRide", "VirtualRun")


def derived_torque(avg_power, avg_cadence):
    """Näherung des Ø-Drehmoments aus Ø Leistung und Ø Trittfrequenz: M = P / (2π · n / 60).
    None ohne gültige, positive Werte."""
    if not _is_num(avg_power) or not _is_num(avg_cadence) or avg_power <= 0 or avg_cadence <= 0:
        return None
    return round(avg_power * 60 / (2 * math.pi * avg_cadence), 1)


def work_kj(joules):
    """Mechanische Arbeit in kJ (kaufmännisch gerundet) aus `icu_joules`; None ohne positiven Wert."""
    j = safe_cast(joules, float)
    if j is None or j <= 0:
        return None
    return int(j / 1000.0 + 0.5)


def _fmt_hr_pair(sm: dict) -> str:
    """„Ø / Max“ der Herzfrequenz für Übersichtstabellen."""
    avg_hr, max_hr = sm.get("avg_hr"), sm.get("max_hr")
    if not avg_hr and not max_hr:
        return "-"
    return f"{avg_hr or '-'} / {max_hr or '-'}"


def _fmt_cadence_torque(sm: dict, sport) -> str:
    """Ø Trittfrequenz und Ø-Drehmoment (gemessen, sonst aus Ø Leistung/TF genähert); Lauf: Schrittfrequenz."""
    if sport == "running":
        spm = sm.get("avg_cadence_spm")
        return f"{spm} spm" if spm else "-"
    cad = sm.get("avg_cadence")
    if not cad:
        return "-"
    trq = sm.get("avg_torque") or derived_torque(sm.get("avg_power"), cad)
    return f"{cad} rpm / {trq:.1f} Nm" if trq else f"{cad} rpm"


def _fmt_work(sm: dict):
    """Arbeit als Text: gemessen (`work_kj` aus `icu_joules`), sonst genähert aus Ø Leistung × Bewegungszeit
    (ältere Cache-Einträge ohne `work_kj`) und mit „≈“ gekennzeichnet; None ohne Leistung."""
    work = sm.get("work_kj")
    if work:
        return f"{work} kJ"
    p, d = sm.get("avg_power"), sm.get("duration_sec")
    if _is_num(p) and _is_num(d) and p > 0 and d > 0:
        return f"≈{int(p * d / 1000.0 + 0.5)} kJ"
    return None


def _fmt_work_carbs(sm: dict) -> str:
    """Arbeit (kJ) und verbrauchte Kohlenhydrate für Übersichtstabellen."""
    work, carbs = _fmt_work(sm), sm.get("carbs_used_g")
    parts = []
    if work:
        parts.append(work)
    if carbs:
        parts.append(f"{carbs} g KH")
    return " / ".join(parts) if parts else "-"


# Lesbare Umgebung zu den Schlüsseln aus `_md_activity_block` ("Lauf"/"drinnen"/"draussen").
ENV_LABELS = {"drinnen": "Rolle / Smart-Trainer (drinnen)", "draussen": "Strasse (draussen)", "Lauf": "Lauf"}


def activity_ftp(act: dict, profile: dict = None):
    """FTP, die für diese Einheit galt.

    Vorrang hat der Wert der Einheit selbst (`icu_ftp`): Intervals.icu setzt ihn am
    Trainingstag — auf der Rolle die Indoor-FTP, draussen die Outdoor-FTP. Fehlt er
    (älterer Cache-Eintrag), gilt die passende FTP aus dem aktuellen Profil.
    """
    act = act or {}
    sm = act.get("session_metrics") or {}
    own = safe_cast(sm.get("ftp_w") or act.get("icu_ftp"), int)
    if own and own > 0:
        return own

    profile = profile or {}
    sport = act.get("sport") or sport_of(act.get("type"))
    if sport == "running":
        return safe_cast((profile.get("running") or {}).get("run_ftp"), int)
    cyc = profile.get("cycling") or {}
    preferred = cyc.get("ftp_indoor") if _is_indoor(act) else cyc.get("ftp_outdoor")
    # Ohne eigene Indoor-FTP gilt auf der Rolle die Outdoor-FTP (so rechnet auch
    # Intervals.icu); das Profil zeigt dann aber keine „FTP drinnen“ mehr an.
    return safe_cast(preferred or cyc.get("ftp_outdoor") or cyc.get("ftp"), int)


def activity_weight(act: dict, profile: dict = None, wellness_map: dict = None):
    """Körpergewicht am Tag dieser Einheit (für W/kg).

    Reihenfolge: Gewicht der Einheit (`icu_weight`) → Wellness-Gewicht des Tages →
    aktuelles Gewicht aus dem Profil. So stimmt W/kg auch für Einheiten aus einem
    älteren Cache, dem das Feld noch fehlt.
    """
    act = act or {}
    sm = act.get("session_metrics") or {}
    own = safe_cast(sm.get("weight_kg") or act.get("icu_weight"), float)
    if own and own > 0:
        return own

    day = str(act.get("date") or act.get("start_date_local") or "")[:10]
    if wellness_map and day:
        from_wellness = safe_cast((wellness_map.get(day) or {}).get("weight_kg"), float)
        if from_wellness and from_wellness > 0:
            return from_wellness

    profile = profile or {}
    return (profile.get("cycling") or {}).get("weight_kg") or \
        (profile.get("running") or {}).get("weight_kg")


def _weight_on_or_before(days: list, target: str):
    """Letztes Gewicht an oder vor `target` aus [(datum, record), …] (aufsteigend)."""
    found = None
    for day, rec in days:
        if day > target:
            break
        if rec.get("weight_kg"):
            found = rec["weight_kg"]
    return found


def summarize_body_metrics(wellness_map: dict, today=None) -> dict:
    """Tagesaktuelle Körperwerte aus den Wellness-Daten.

    - Gewicht: letzter Wert bis heute, dazu ob an dem Tag gewogen wurde (Körperfett
      vorhanden) oder der Sync den Vortageswert übernommen hat.
    - Trend: 7- und 28-Tage-Mittel sowie die Veränderung gegenüber vor 28 Tagen.
    - VO2max: letzter Wert mit Datum (Garmin schätzt ihn nur alle paar Wochen neu).
    """
    from datetime import date as _date, timedelta as _td

    if not wellness_map:
        return {}
    today = today or _date.today()
    today_iso = today.isoformat()
    days = sorted((str(d)[:10], rec) for d, rec in wellness_map.items()
                  if isinstance(rec, dict) and str(d)[:10] <= today_iso)
    if not days:
        return {}

    out = {}
    weighed = [(d, r) for d, r in days if r.get("weight_kg")]
    if weighed:
        last_day, last = weighed[-1]
        out["weight_kg"] = round(last["weight_kg"], 2)
        out["weight_date"] = last_day
        out["weight_measured"] = bool(last.get("body_fat_pct"))

        # Mittel nur über echte Wiegetage (Körperfett vorhanden): Der Sync schreibt
        # an Tagen ohne Wiegen das letzte Gewicht fort, an echten Daten waren das
        # 278 von 366 Tagen. Ohne Körperfett-Angaben überhaupt (Waage ohne
        # Körperfett) lässt sich nicht unterscheiden; dann zählen alle Tage.
        real_days = [(d, r) for d, r in weighed if r.get("body_fat_pct")] or weighed

        def window_mean(n):
            since = (today - _td(days=n - 1)).isoformat()
            values = [r["weight_kg"] for d, r in real_days if d >= since]
            return round(sum(values) / len(values), 2) if values else None

        out["weight_avg_7d"] = window_mean(7)
        out["weight_avg_28d"] = window_mean(28)
        before = _weight_on_or_before(days, (today - _td(days=28)).isoformat())
        if before:
            out["weight_change_28d"] = round(last["weight_kg"] - before, 2)

    measured = [(d, r) for d, r in days if r.get("body_fat_pct")]
    if measured:
        out["body_fat_pct"] = round(measured[-1][1]["body_fat_pct"], 1)
        out["last_weigh_in_date"] = measured[-1][0]
        since = (today - _td(days=27)).isoformat()
        out["weigh_ins_28d"] = sum(1 for d, _ in measured if d >= since)

    vo2 = [(d, r["vo2max"]) for d, r in days if r.get("vo2max")]
    if vo2:
        out["vo2max"] = vo2[-1][1]
        out["vo2max_date"] = vo2[-1][0]

    return out


# --- HRV-Streams: DFA α1 und Atemfrequenz ---
# Intervals.icu berechnet beides nicht selbst: DFA α1 kommt aus dem FIT-Entwicklerfeld
# „Alpha1“ (ErgCockpit, alphaHRV), die Atemfrequenz aus dem Aufzeichnungsgerät. Welche
# Streams eine Einheit hat, steht in `stream_types` (Liste und Details).
HRV_STREAM_TYPES = ("dfa_a1", "respiration")
HRV_STREAM_REQUEST = "dfa_a1,respiration,heartrate,watts"
DFA_HRVT1 = 0.75   # aerobe Schwelle (HRVT1)
DFA_HRVT2 = 0.5    # anaerobe Schwelle (HRVT2)
HRV_MIN_SAMPLES = 60        # mindestens 1 min gültiges α1
HRVT1_MIN_SAMPLES = 300     # mindestens 5 min Paare für die Schwellen-Schätzung
# Eine Schwelle lässt sich nur aus einer Einheit schätzen, die die Intensität deutlich
# verändert (Stufen/Rampe): Spanne P10–P90 der x-Werte und ein klarer Abfall von α1.
HRVT1_MIN_SPAN_HR = 15      # bpm
HRVT1_MIN_SPAN_W = 40       # W
HRVT1_MAX_R = -0.5          # Korrelation α1 ~ x mindestens so negativ


def wants_hrv_streams(activity: dict) -> bool:
    """True, wenn die Einheit laut `stream_types` DFA α1 oder Atemfrequenz hat."""
    types = activity.get("stream_types") if isinstance(activity, dict) else None
    return isinstance(types, list) and any(t in types for t in HRV_STREAM_TYPES)


def _hrvt1_estimate(alphas: list, xs: list, lower: float, min_span: float):
    """x-Wert (HF oder Watt), bei dem die Regressionsgerade α1 = a + b·x die 0,75 schneidet.

    Nur Sekunden mit gültigem α1 und x > `lower`. None, wenn zu wenige Paare, α1 die
    Schwelle nicht überstreicht, die Intensität zu wenig variiert (P10–P90 < `min_span`,
    etwa eine gleichmässige Grundlagen- oder Erholungsfahrt), α1 nicht klar mit x fällt
    (Korrelation > HRVT1_MAX_R) oder der Schnitt ausserhalb der gemessenen x-Werte läge
    (keine Extrapolation)."""
    pts = [(float(x), a) for a, x in zip(alphas, xs) if a is not None and _is_num(x) and x > lower]
    if len(pts) < HRVT1_MIN_SAMPLES:
        return None
    ys = [a for _, a in pts]
    if not (min(ys) < DFA_HRVT1 < max(ys)):
        return None
    n = len(pts)
    xs_sorted = sorted(x for x, _ in pts)
    if xs_sorted[int(0.9 * (n - 1))] - xs_sorted[int(0.1 * (n - 1))] < min_span:
        return None
    mean_x = sum(x for x, _ in pts) / n
    mean_y = sum(ys) / n
    sxx = sum((x - mean_x) * (x - mean_x) for x, _ in pts)
    sxy = sum((x - mean_x) * (a - mean_y) for x, a in pts)
    syy = sum((a - mean_y) * (a - mean_y) for a in ys)
    if sxx <= 0 or syy <= 0:
        return None
    if sxy / math.sqrt(sxx * syy) > HRVT1_MAX_R:
        return None
    slope = sxy / sxx
    if slope >= 0:
        return None
    x_at = mean_x + (DFA_HRVT1 - mean_y) / slope
    if not (min(x for x, _ in pts) <= x_at <= max(x for x, _ in pts)):
        return None
    return int(round(x_at))


def summarize_hrv_streams(streams) -> dict:
    """Kennzahlen aus den Streams `dfa_a1` und `respiration` (eine Probe je Sekunde).

    α1: Mittel, gültige Zeit, Zeit über HRVT1 (0,75) und unter HRVT2 (0,5) sowie die
    HF/Leistung am Schnitt mit 0,75 (lineare Regression). Atemfrequenz: Mittel und Maximum.
    Leeres Dict, wenn nichts auswertbar ist."""
    if not isinstance(streams, list):
        return {}
    stream_map = {s.get("type"): s.get("data") for s in streams if isinstance(s, dict)}
    out = {}
    dfa = stream_map.get("dfa_a1")
    if isinstance(dfa, list):
        alphas = [float(v) if _is_num(v) and 0 < v <= 2.0 else None for v in dfa]
        valid = [a for a in alphas if a is not None]
        if len(valid) >= HRV_MIN_SAMPLES:
            out["dfa_a1_avg"] = round(sum(valid) / len(valid), 2)
            out["dfa_a1_valid_sec"] = len(valid)
            out["dfa_a1_above_hrvt1_sec"] = sum(1 for a in valid if a > DFA_HRVT1)
            out["dfa_a1_below_hrvt2_sec"] = sum(1 for a in valid if a < DFA_HRVT2)
            hr = stream_map.get("heartrate")
            if isinstance(hr, list):
                hr_at = _hrvt1_estimate(alphas, hr, 40, HRVT1_MIN_SPAN_HR)
                if hr_at is not None:
                    out["hrvt1_hr"] = hr_at
            watts = stream_map.get("watts")
            if isinstance(watts, list):
                w_at = _hrvt1_estimate(alphas, watts, 20, HRVT1_MIN_SPAN_W)
                if w_at is not None:
                    out["hrvt1_power"] = w_at
    resp = stream_map.get("respiration")
    if isinstance(resp, list):
        rates = [float(v) for v in resp if _is_num(v) and 4 <= v <= 80]
        if len(rates) >= 3:
            out["respiration_avg"] = round(sum(rates) / len(rates), 1)
            out["respiration_max"] = round(max(rates), 1)
    return out


def extract_metrics(basic: dict, details: dict, raw_intervals: list,
                    wellness_for_date: dict = None, deep_analysis: dict = None,
                    context_factors: dict = None, hrv_summary: dict = None) -> dict:
    data = {**basic, **details}

    avg_power = safe_cast(data.get("icu_average_watts"), int)
    norm_power = safe_cast(data.get("icu_weighted_avg_watts"), int)
    has_power_data = bool(avg_power and avg_power > 0)

    raw_if = safe_cast(data.get("icu_intensity"), float)
    if raw_if and raw_if > 5:
        raw_if = raw_if / 100.0

    sport = sport_of(data.get("type"))

    # Zonen: Power, Pace und Herzfrequenz (unterstützt Dicts & Integer-Listen)
    power_zones_sec = parse_zone_times(data.get("icu_zone_times"))

    # Das Feld heisst tatsächlich `pace_zone_times` — mit dem zuvor verwendeten
    # Namen `icu_pace_zone_times` blieb die Pace-Zonen-Tabelle immer leer.
    # `gap_zone_times` ist die steigungsbereinigte Variante; intervals.icu bevorzugt
    # sie, wenn im Profil `use_gap_zone_times` gesetzt ist.
    if data.get("use_gap_zone_times") and data.get("gap_zone_times"):
        pace_zones_sec = parse_zone_times(data.get("gap_zone_times"))
        pace_zones_basis = "GAP (steigungsbereinigt)"
    else:
        pace_zones_sec = parse_zone_times(
            data.get("pace_zone_times") or data.get("icu_pace_zone_times"))
        pace_zones_basis = "Pace"

    hr_zones_sec = parse_zone_times(data.get("icu_hr_zone_times") or data.get("hr_zone_times"))

    # Zonengrenzen der Aktivität sichern, damit der Bericht sie ausweisen kann.
    zone_bounds = zone_bounds_from_activity(data, sport)

    hrr_data = data.get("icu_hrr", {})
    hrr_value = hrr_data.get("hrr") if isinstance(hrr_data, dict) else None

    # Subjektives Feedback & Metadaten
    feel_val = safe_cast(data.get("feel"), int)
    # RPE (1–10): Intervals.icu führt die selbst eingetragene Belastung in `icu_rpe`
    # (Eingabe in Intervals.icu oder ErgCockpit); `perceived_exertion` stammt aus
    # importierten Aktivitäten (z. B. Strava). Die eigene Angabe hat Vorrang.
    rpe_val = safe_cast(data.get("icu_rpe"), float)
    if rpe_val is None:
        rpe_val = safe_cast(data.get("perceived_exertion"), float)
    trainer_val = data.get("trainer") if "trainer" in data else None
    desc_val = str(data.get("description") or data.get("icu_athlete_comments") or "").strip() or None

    session_metrics = {
        "duration_sec": safe_cast(data.get("moving_time"), int),
        "elapsed_time_sec": safe_cast(data.get("elapsed_time"), int),
        "distance_m": safe_cast(data.get("distance"), float),
        "elevation_gain_m": safe_cast(data.get("total_elevation_gain"), float),
        "elevation_loss_m": safe_cast(data.get("total_elevation_loss"), float),
        "avg_power": avg_power,
        "max_power": safe_cast(data.get("icu_pm_p_max"), int),
        "norm_power": norm_power,
        "avg_hr": safe_cast(data.get("average_heartrate"), int),
        "max_hr": safe_cast(data.get("max_heartrate"), int),
        "avg_cadence": safe_cast(data.get("average_cadence"), int),
        "avg_torque": safe_cast(data.get("average_torque"), float),
        "training_stress_score": safe_cast(data.get("icu_training_load"), int),
        "intensity_factor": raw_if,
        "variability_index": safe_cast(data.get("icu_variability_index"), float),
        "efficiency_factor": safe_cast(data.get("icu_efficiency_factor"), float),
        "aerobic_decoupling": safe_cast(data.get("decoupling"), float),
        "calories": safe_cast(data.get("calories"), int),
        "carbs_used_g": safe_cast(data.get("carbs_used"), int),
        "work_kj": work_kj(data.get("icu_joules")),
        "ctl_fitness": safe_cast(data.get("icu_ctl"), float),
        "atl_fatigue": safe_cast(data.get("icu_atl"), float),
        "joules_above_ftp": safe_cast(data.get("icu_joules_above_ftp"), int),
        "max_wbal_depletion": safe_cast(data.get("icu_max_wbal_depletion"), int),
        "heart_rate_recovery": safe_cast(hrr_value, int),
        "polarization_index": safe_cast(data.get("polarization_index"), float),
        "power_zones_sec": power_zones_sec,
        "hr_zones_sec": hr_zones_sec,
        "feel": feel_val,
        "perceived_exertion": rpe_val,
        "trainer": trainer_val,
        # Stand am Trainingstag: Intervals.icu setzt das Tagesgewicht (Withings)
        # und die jeweils gültige FTP — auf der Rolle die Indoor-FTP.
        "weight_kg": safe_cast(data.get("icu_weight"), float),
        "ftp_w": safe_cast(data.get("icu_ftp"), int),
        "eftp_w": safe_cast(data.get("icu_rolling_ftp"), int),
    }

    # --- Lauf-spezifische Kennzahlen (Pace/GAP/Cadence/Stride) ---
    if sport == "running":
        session_metrics["avg_pace_sec_per_km"] = speed_to_pace(data.get("average_speed"))
        session_metrics["gap_pace_sec_per_km"] = speed_to_pace(data.get("gap"))
        raw_cad = safe_cast(data.get("average_cadence"), float)
        session_metrics["avg_cadence_spm"] = int(round(raw_cad * 2)) if raw_cad else None
        session_metrics["avg_stride_m"] = safe_cast(data.get("average_stride"), float)
        if pace_zones_sec:
            session_metrics["pace_zones_sec"] = pace_zones_sec
    if hrv_summary:
        session_metrics.update(hrv_summary)

    processed_intervals = []
    for i, lap in enumerate(raw_intervals):
        if not isinstance(lap, dict):
            continue

        dur = safe_cast(lap.get("moving_time", lap.get("elapsed_time")), int)
        if not dur or dur < 5:
            continue

        interval = {
            "interval_number": i + 1,
            "label": str(lap.get("label") or lap.get("type", f"Interval {i+1}")),
            "start_offset_sec": safe_cast(lap.get("start_time"), int),
            "duration_sec": dur,
            "avg_power": safe_cast(lap.get("average_watts"), int),
            "max_power": safe_cast(lap.get("max_watts"), int),
            "norm_power": safe_cast(lap.get("weighted_average_watts"), int),
            "avg_hr": safe_cast(lap.get("average_heartrate"), int),
            "max_hr": safe_cast(lap.get("max_heartrate"), int),
            "min_hr": safe_cast(lap.get("min_heartrate"), int),
            "avg_cadence": safe_cast(lap.get("average_cadence"), int),
            "avg_torque": safe_cast(lap.get("average_torque"), float),
            "distance_m": safe_cast(lap.get("distance"), float),
            "elevation_gain_m": safe_cast(lap.get("total_elevation_gain"), float),
            "elevation_loss_m": safe_cast(lap.get("total_elevation_loss"), float),
            "intensity_pct": safe_cast(lap.get("intensity"), float),
            "joules_above_ftp": safe_cast(lap.get("joules_above_ftp"), int),
            "wbal_min": safe_cast(lap.get("wbal_min"), int),
            "decoupling": safe_cast(lap.get("decoupling"), float),
            "is_work_interval": (str(lap.get("type", "")).upper() == "WORK")
        }
        if sport == "running":
            interval["avg_pace_sec_per_km"] = speed_to_pace(lap.get("average_speed"))
            interval["gap_pace_sec_per_km"] = speed_to_pace(lap.get("gap"))
        # Nur vorhanden, wenn die Aufzeichnung DFA α1 / Atemfrequenz enthält.
        dfa_iv = safe_cast(lap.get("average_dfa_a1"), float)
        if dfa_iv is not None and dfa_iv > 0:
            interval["avg_dfa_a1"] = round(dfa_iv, 2)
        resp_iv = safe_cast(lap.get("average_respiration"), float)
        if resp_iv is not None and resp_iv > 0:
            interval["avg_respiration"] = round(resp_iv, 1)
        processed_intervals.append(interval)

    result = {
        "id": str(data.get("id")),
        "date": str(data.get("start_date_local", "")),
        "name": str(data.get("name", "Unbenannt")),
        "type": str(data.get("type", "Ride")),
        "sport": sport,
        "source": "intervals.icu",
        "description": desc_val,
        "has_power_data": has_power_data,
        "session_metrics": session_metrics,
        "intervals": processed_intervals
    }
    # Zonengrenzen zum Zeitpunkt der Einheit — genauer als das heutige Profil.
    if any(zone_bounds.values()):
        result["zone_bounds"] = zone_bounds
    if pace_zones_sec:
        result["pace_zones_basis"] = pace_zones_basis
    if wellness_for_date:
        result["recovery_context"] = wellness_for_date
    if deep_analysis:
        result["deep_analysis"] = deep_analysis
    if context_factors:
        result["context_factors"] = context_factors
    return result


def prune_empty_and_nulls(obj):
    """Rekursives Bereinigen von Datenstrukturen:
    Entfernt None, leere Strings und leere Dictionaries/Listen,
    behält aber 0, 0.0 und False präzise bei."""
    if isinstance(obj, dict):
        cleaned = {}
        for k, v in obj.items():
            if v is None or v == "":
                continue
            pruned_v = prune_empty_and_nulls(v)
            if pruned_v is None or (isinstance(pruned_v, (dict, list)) and len(pruned_v) == 0):
                continue
            cleaned[k] = pruned_v
        return cleaned
    elif isinstance(obj, list):
        cleaned = []
        for item in obj:
            if item is None or item == "":
                continue
            pruned_item = prune_empty_and_nulls(item)
            if pruned_item is not None and (not isinstance(pruned_item, (dict, list)) or len(pruned_item) > 0):
                cleaned.append(pruned_item)
        return cleaned
    return obj


def filter_work_intervals(intervals: list, max_laps: int = 15) -> list:
    """Filtert Intervall-Listen auf relevante Arbeitsabschnitte (Work-Laps).
    Falls keine als 'WORK' markiert sind, werden die signifikantesten Abschnitte
    beibehalten."""
    if not intervals or not isinstance(intervals, list):
        return []
    work_laps = [lap for lap in intervals if isinstance(lap, dict) and lap.get("is_work_interval") is True]
    if work_laps:
        if len(work_laps) > max_laps:
            work_laps.sort(key=lambda x: (x.get("avg_power") or 0) * (x.get("duration_sec") or 0), reverse=True)
            work_laps = work_laps[:max_laps]
            work_laps.sort(key=lambda x: x.get("interval_number", 0))
        return work_laps

    if len(intervals) <= 5:
        return intervals

    selected = sorted(intervals, key=lambda x: (x.get("avg_power") or 0) * (x.get("duration_sec") or 0), reverse=True)[:5]
    selected.sort(key=lambda x: x.get("interval_number", 0))
    return selected


def optimize_activity_for_history(activity: dict, is_recent: bool = False) -> dict:
    """Optimiert eine Aktivität für den Historien-Export (Tiered Window & Redundanzabbau)."""
    act_copy = dict(activity)

    # 1. recovery_context entfernen (Redundanz zu wellness_daily)
    act_copy.pop("recovery_context", None)

    # Interner Vermerk des Kurven-Nachlaufs ("diese Einheit hat keine
    # Bestwerte-Kurve"). Er steuert den Abruf und gehört nicht in den Export.
    act_copy.pop("power_curve_unavailable", None)
    act_copy.pop(DEEP_MISSING_FLAG, None)
    act_copy.pop(DEEP_DONE_FLAG, None)

    # 2. deep_analysis anpassen
    deep = act_copy.get("deep_analysis")
    if deep and isinstance(deep, dict):
        d_copy = dict(deep)
        d_copy.pop("power_timeseries", None)
        d_copy.pop("pace_timeseries", None)
        d_copy.pop(SERIES_PROFILE_KEY, None)
        if not is_recent:
            d_copy.pop("power_distribution", None)
            d_copy.pop("pace_distribution", None)
            d_copy.pop("pacing_segments", None)
            d_copy.pop("coasting_stats", None)
        act_copy["deep_analysis"] = d_copy

    # 3. Intervalle anpassen
    raw_intervals = act_copy.get("intervals", [])
    if is_recent:
        act_copy["intervals"] = filter_work_intervals(raw_intervals)
    else:
        act_copy.pop("intervals", None)

    return act_copy


def build_final_json(activities_list: list, profile: dict, wellness_map: dict = None,
                      mode: str = "quick", recent_days: int = 30) -> dict:
    """Erstellt das fertige Export-Dictionary.
    mode='quick': maximale Detailtiefe (alle Zeitreihen, Intervalle, HRV-Kontext).
    mode='history': gestufte Historien-Optimierung (Tiered Window, keine Zeitreihen)."""
    sorted_activities = sorted(activities_list, key=lambda x: x.get("date", ""), reverse=True)

    prof_copy = dict(profile) if isinstance(profile, dict) else {}
    if mode == "quick" and sorted_activities:
        sports_present = {a.get("sport") for a in sorted_activities if isinstance(a, dict)}
        if sports_present == {"cycling"}:
            prof_copy.pop("running", None)
        elif sports_present == {"running"}:
            prof_copy.pop("cycling", None)

    if mode == "history":
        from datetime import datetime, timedelta
        latest_date = None
        for a in sorted_activities:
            d_str = str(a.get("date", ""))[:10]
            if len(d_str) == 10:
                try:
                    latest_date = datetime.strptime(d_str, "%Y-%m-%d")
                    break
                except ValueError:
                    pass
        if not latest_date:
            latest_date = datetime.now()

        cutoff_date = (latest_date - timedelta(days=recent_days)).strftime("%Y-%m-%d")

        optimized_activities = []
        for act in sorted_activities:
            act_date = str(act.get("date", ""))[:10]
            is_recent = (act_date >= cutoff_date) if act_date else False
            optimized_activities.append(optimize_activity_for_history(act, is_recent=is_recent))
        sorted_activities = optimized_activities

    final = {
        "user_profile": prof_copy,
        "activities": sorted_activities
    }
    if wellness_map:
        final["wellness_daily"] = [
            {"date": date, **rec}
            for date, rec in sorted(wellness_map.items())
        ]
    return prune_empty_and_nulls(final)


# =========================================================================
# --- Trendauswertung über Zeitblöcke ---
#
# Eine flache Liste einzelner Einheiten ist für eine KI kaum auswertbar: Um einen
# Trend zu erkennen, müsste sie hunderte Zeilen im Kopf mitteln — das Ergebnis wäre
# geschätzt, nicht gerechnet. Die folgenden Funktionen berechnen die Vergleiche
# deshalb vorab und geben sie als kompakte Blöcke aus.
# =========================================================================

# Im Markdown dargestellte Dauern der Bestwerte-Kurven. Berechnet wird über alle
# Dauern aus POWER_CURVE_DURATIONS; angezeigt wird diese Auswahl, damit die
# Tabellen lesbar bleiben.
MMP_DISPLAY_DURATIONS = ["5s", "1min", "5min", "20min", "60min"]
PACE_DISPLAY_DURATIONS = ["1min", "5min", "20min", "60min"]

# Filter für vergleichbare Grundlagen-Einheiten. Ohne diese Eingrenzung würde der
# Effizienz-Trend vor allem abbilden, wie hart im jeweiligen Monat trainiert wurde.
# IF ≤ 0,75 entspricht der Obergrenze von Coggan-Z2 (56–75 % FTP). Mit 0,85 liefen
# Tempo- und Sweetspot-Einheiten in den „Grundlagen“-Trend.
ENDURANCE_MIN_DURATION_SEC = 2700
ENDURANCE_MAX_IF = 0.75

# Ab wie vielen Vortagen eine HRV-Baseline als belastbar gilt.
WELLNESS_BASELINE_MIN_DAYS = 10
WELLNESS_BASELINE_WINDOW_DAYS = 30


def power_curve_from_response(pc) -> dict:
    """Wandelt die Antwort von /activity/{id}/power-curve in {"5s": 900, ...}.

    Gemeinsam genutzt von Desktop- und Android-Version, damit die Zuordnung von
    Sekunden zu Dauer-Labels nicht mehrfach existiert.
    """
    if not isinstance(pc, dict):
        return {}
    secs, watts = pc.get("secs"), pc.get("watts")
    if not isinstance(secs, list) or not isinstance(watts, list):
        return {}

    lookup = dict(zip(secs, watts))
    out = {}
    for d in POWER_CURVE_DURATIONS:
        val = lookup.get(d)
        if val is not None:
            out[fmt_duration(d)] = int(val)
    return out


def month_of(activity: dict) -> str:
    """Monatsschlüssel "YYYY-MM" einer Aktivität; leer bei fehlendem Datum."""
    date_str = str(activity.get("date", ""))[:7]
    return date_str if len(date_str) == 7 else ""


def group_by_month(activities: list) -> dict:
    """Gruppiert Aktivitäten nach Monat, aufsteigend sortiert."""
    grouped = {}
    for act in activities or []:
        if not isinstance(act, dict):
            continue
        key = month_of(act)
        if key:
            grouped.setdefault(key, []).append(act)
    return dict(sorted(grouped.items()))


def _mean(values):
    vals = [v for v in values if _is_num(v)]
    return (sum(vals) / len(vals)) if vals else None


def _stdev(values):
    """Stichproben-Standardabweichung; None bei weniger als zwei Werten."""
    vals = [v for v in values if _is_num(v)]
    if len(vals) < 2:
        return None
    avg = sum(vals) / len(vals)
    return (sum((v - avg) ** 2 for v in vals) / (len(vals) - 1)) ** 0.5


def _median(values):
    """Median — unempfindlich gegen einzelne Ausreisser."""
    vals = sorted(v for v in values if _is_num(v))
    if not vals:
        return None
    mid = len(vals) // 2
    return vals[mid] if len(vals) % 2 else (vals[mid - 1] + vals[mid]) / 2.0


# Entkopplung ausserhalb dieses Bereichs ist ein Zusammenbruch der Metrik, kein
# Trainingsbefund: Bei sehr niedriger Intensität wird der Leistung-zu-Herzfrequenz-
# Quotient instabil. In echten Daten trat -400 % bei einer Einheit mit IF 0.39 auf,
# während alle übrigen Werte zwischen -19 % und +26 % lagen.
DECOUPLING_PLAUSIBLE_RANGE = 50.0

# Ab diesem Wert ist eine Einheit erwähnenswert. Das ist ausdrücklich **kein** Fehler:
# Bei Gruppenausfahrten oder Rennen — Führungsarbeit, danach ruhig im Feld — ist eine
# hohe Entkopplung zu erwarten und beschreibt den Verlauf der Fahrt.
DECOUPLING_NOTABLE_THRESHOLD = 15.0


def plausible_decoupling(values):
    """Filtert Entkopplungs-Artefakte heraus (siehe DECOUPLING_PLAUSIBLE_RANGE)."""
    return [v for v in values
            if _is_num(v) and abs(v) <= DECOUPLING_PLAUSIBLE_RANGE]


def is_endurance_session(activity: dict) -> bool:
    """Vergleichbare Grundlagen-Einheit mit Leistungs- und Herzfrequenzdaten."""
    sm = activity.get("session_metrics") or {}
    duration = sm.get("duration_sec") or 0
    intensity = sm.get("intensity_factor")
    # Ohne IF ist nicht belegt, dass es eine Grundlagen-Einheit war: nicht mitzählen.
    return bool(
        duration >= ENDURANCE_MIN_DURATION_SEC
        and _is_num(intensity) and intensity <= ENDURANCE_MAX_IF
        and sm.get("efficiency_factor") is not None
        and sm.get("avg_hr")
    )


def build_mmp_progression(activities: list, weight_kg: float = None,
                          wellness_map: dict = None) -> dict:
    """Bestwerte je Monat plus Saison-Bestwert, getrennt nach Sport.

    Rad: höchste Leistung je Dauer (mehr ist besser).
    Lauf: schnellste Pace je Dauer (weniger ist besser).

    Gibt zusätzlich je Monat die Zahl der beitragenden Einheiten aus — ein
    Bestwert aus zwei Einheiten ist anders zu lesen als einer aus zwölf.

    `season_best_wkg` ist der beste Wert in W/kg — jede Einheit mit ihrem eigenen
    Tagesgewicht gerechnet. Mit dem heutigen Gewicht wären Bestwerte aus einer
    schwereren oder leichteren Phase verzerrt.
    """
    result = {"cycling": {"months": {}, "season_best": {}, "season_best_wkg": {},
                          "weight_kg": weight_kg},
              "running": {"months": {}, "season_best": {}}}

    fallback_profile = {"cycling": {"weight_kg": weight_kg}} if weight_kg else None
    best_wkg = result["cycling"]["season_best_wkg"]
    for act in activities or []:
        if act.get("sport") == "running":
            continue
        curve = (act.get("deep_analysis") or {}).get("power_curve") or {}
        weight = activity_weight(act, fallback_profile, wellness_map) if curve else None
        if not weight:
            continue
        for label, value in curve.items():
            if isinstance(value, (int, float)):
                best_wkg[label] = max(best_wkg.get(label, 0), round(value / weight, 2))

    for month, month_acts in group_by_month(activities).items():
        for sport, curve_key, better in (("cycling", "power_curve", max),
                                         ("running", "pace_curve", min)):
            bests, contributing = {}, 0
            for act in month_acts:
                if act.get("sport") != sport:
                    continue
                curve = (act.get("deep_analysis") or {}).get(curve_key) or {}
                if not curve:
                    continue
                contributing += 1
                for label, value in curve.items():
                    if not isinstance(value, (int, float)):
                        continue
                    bests[label] = better(bests.get(label, value), value)

            if bests:
                result[sport]["months"][month] = {"values": bests, "sessions": contributing}
                for label, value in bests.items():
                    season = result[sport]["season_best"]
                    season[label] = better(season.get(label, value), value)

    return result


def build_efficiency_trend(activities: list) -> dict:
    """Aerobe Effizienz, Entkopplung und HF-Erholung je Monat.

    Mittelt ausschliesslich über vergleichbare Grundlagen-Einheiten; die Zahl der
    einbezogenen Einheiten wird mitgegeben, damit dünne Monate erkennbar bleiben.
    """
    trend = {}
    for month, month_acts in group_by_month(activities).items():
        for sport in ("cycling", "running"):
            sessions = [a for a in month_acts
                        if a.get("sport") == sport and is_endurance_session(a)]
            if not sessions:
                continue
            metrics = [a.get("session_metrics") or {} for a in sessions]

            # Entkopplung je Einheit einsammeln, damit Spanne und auffällige Fahrten
            # nachvollziehbar bleiben. Ein blosser Monatswert würde verbergen, dass
            # etwa eine Gruppenausfahrt völlig anders verlaufen ist als der Rest.
            per_session = [
                (m.get("aerobic_decoupling"), str(a.get("date", ""))[:10],
                 a.get("name", "Unbenannt"))
                for a, m in zip(sessions, metrics)
                if m.get("aerobic_decoupling") is not None
            ]
            usable = [(v, d, n) for v, d, n in per_session
                      if abs(v) <= DECOUPLING_PLAUSIBLE_RANGE]
            discarded = [(v, d, n) for v, d, n in per_session
                         if abs(v) > DECOUPLING_PLAUSIBLE_RANGE]
            notable = sorted((e for e in usable if abs(e[0]) >= DECOUPLING_NOTABLE_THRESHOLD),
                             key=lambda e: -abs(e[0]))

            values = [v for v, _, _ in usable]
            trend.setdefault(month, {})[sport] = {
                "sessions": len(sessions),
                "efficiency_factor": _mean(m.get("efficiency_factor") for m in metrics),
                # Median als typischer Wert — robust gegen den Artefakt-Fall. Spanne und
                # Einzelnennungen stehen daneben, damit nichts unter den Tisch fällt.
                "decoupling": _median(values),
                "decoupling_min": min(values) if values else None,
                "decoupling_max": max(values) if values else None,
                "decoupling_sessions": len(values),
                "decoupling_notable": notable,
                "decoupling_discarded": discarded,
                "hrr": _median(m.get("heart_rate_recovery") for m in metrics),
                "avg_hr": _mean(m.get("avg_hr") for m in metrics),
            }
    return trend


def build_load_balance(activities: list, wellness_map: dict = None) -> dict:
    """Volumen und Belastung je Monat, ergänzt um Form-Werte zum Monatsende."""
    balance = {}

    for month, month_acts in group_by_month(activities).items():
        metrics = [a.get("session_metrics") or {} for a in month_acts]
        entry = {
            "sessions": len(month_acts),
            "duration_sec": sum(m.get("duration_sec") or 0 for m in metrics),
            "tss": sum(m.get("training_stress_score") or 0 for m in metrics),
            "distance_m": sum(m.get("distance_m") or 0 for m in metrics),
            "elevation_gain_m": sum(m.get("elevation_gain_m") or 0 for m in metrics),
            "cycling_sessions": sum(1 for a in month_acts if a.get("sport") == "cycling"),
            "running_sessions": sum(1 for a in month_acts if a.get("sport") == "running"),
        }

        # Form-Werte vom letzten Wellness-Tag des Monats.
        if wellness_map:
            days = sorted(d for d in wellness_map if str(d)[:7] == month and isinstance(wellness_map[d], dict))
            if days:
                form_days = [d for d in days if wellness_map[d].get("ctl_fitness") is not None]
                last = wellness_map[form_days[-1] if form_days else days[-1]]
                entry["ctl_fitness"] = last.get("ctl_fitness")
                entry["atl_fatigue"] = last.get("atl_fatigue")
                entry["form_tsb"] = last.get("form_tsb")
                entry["ramp_rate"] = _mean(wellness_map[d].get("ramp_rate") for d in days)

        balance[month] = entry

    return balance


def build_zone_distribution(activities: list) -> dict:
    """Zeitanteile je Trainingszone und Polarisierungsindex, monatsweise."""
    distribution = {}

    for month, month_acts in group_by_month(activities).items():
        hr_zones, power_zones = {}, {}
        for act in month_acts:
            sm = act.get("session_metrics") or {}
            # exclusive_zone_times: „SS" überlappt mit Z3/Z4 und darf nicht in die
            # Anteilsrechnung, sonst ergeben die Prozente in Summe über 100 %.
            for zone_id, secs in exclusive_zone_times(sm.get("hr_zones_sec")).items():
                if isinstance(secs, (int, float)):
                    hr_zones[zone_id] = hr_zones.get(zone_id, 0) + int(secs)
            if act.get("sport") == "cycling":
                for zone_id, secs in exclusive_zone_times(sm.get("power_zones_sec")).items():
                    if isinstance(secs, (int, float)):
                        power_zones[zone_id] = power_zones.get(zone_id, 0) + int(secs)

        if not hr_zones and not power_zones:
            continue

        three = three_zone_split(power_zones)
        distribution[month] = {
            "hr_zones_sec": dict(sorted(hr_zones.items(), key=_zone_sort_key)),
            "power_zones_sec": dict(sorted(power_zones.items(), key=_zone_sort_key)),
            # Aus den summierten Leistungszonen des Monats, nicht als Mittel der
            # Einzelwerte: Der Index beschreibt eine Zeitverteilung. Das Mittel der
            # Einzelwerte lag an echten Daten bei 0,03–1,07, korrekt sind 0,85–1,27.
            "polarization_index": polarization_index(*three) if three else None,
            "power_three_zone_pct": three,
        }

    return distribution


def three_zone_split(power_zones_sec: dict):
    """Leistungszonen → Anteile im 3-Zonen-Modell (niedrig, mittel, hoch) in Prozent.

    Zuordnung wie Intervals.icu beim Polarisationsindex: Z1+Z2 / Z3+Z4 / Z5–Z7
    (an 245 eigenen Einheiten nachgerechnet). „SS“ überlappt und zählt nicht mit.
    """
    zones = {str(k).upper(): v for k, v in (power_zones_sec or {}).items()
             if _is_num(v) and str(k).upper() != "SS"}
    total = sum(zones.values())
    if total <= 0:
        return None
    low = zones.get("Z1", 0) + zones.get("Z2", 0)
    mid = zones.get("Z3", 0) + zones.get("Z4", 0)
    high = total - low - mid
    return (low / total * 100.0, mid / total * 100.0, high / total * 100.0)


def polarization_index(low_pct, mid_pct, high_pct):
    """Polarisationsindex nach Treff et al. 2019 (doi:10.3389/fphys.2019.00707).

    PI = log10(Z1/Z2 × Z3 × 100) mit den Zeitanteilen als Bruch. Sonderfälle wie
    in der Arbeit und bei Intervals.icu: ohne Zeit in Z3 ist PI = 0, ohne Zeit in
    Z2 wird Z2 = 0,01 gesetzt. PI > 2,0 gilt als polarisiert.
    """
    import math
    f1, f2, f3 = low_pct / 100.0, mid_pct / 100.0, high_pct / 100.0
    if f3 <= 0 or f1 <= 0:
        return 0.0
    if f2 <= 0:
        f2 = 0.01
    return round(math.log10(f1 / f2 * f3 * 100.0), 2)


def _zone_sort_key(item):
    """Sortiert Zonen-Labels natürlich (Z2 vor Z10)."""
    label = str(item[0] if isinstance(item, tuple) else item)
    digits = "".join(ch for ch in label if ch.isdigit())
    return (int(digits) if digits else 0, label)


def select_key_sessions(activities: list, limit: int = 8) -> list:
    """Wählt Anker-Einheiten aus, an denen sich die Historie festmachen lässt."""
    candidates = [a for a in (activities or []) if isinstance(a, dict)]
    if not candidates:
        return []

    def metric(act, key):
        return (act.get("session_metrics") or {}).get(key)

    def best_20min(act):
        """20-Minuten-Bestleistung — ausschliesslich Rad.

        Lauf-Leistung (etwa aus einem Stryd-Sensor) liegt in einer ganz anderen
        Grössenordnung: Ein Lauf mit 335 W über 20 min würde jede Radfahrt
        überstrahlen, obwohl die Werte nicht vergleichbar sind.
        """
        if act.get("sport") == "running":
            return None
        return ((act.get("deep_analysis") or {}).get("power_curve") or {}).get("20min")

    picks, seen = [], {}

    def add(act, reason, detail):
        """Nimmt eine Einheit auf; gewinnt sie mehrere Kategorien, werden diese ergänzt.

        Zuvor wurde ein bereits aufgenommener Kandidat schlicht übersprungen — eine
        Kategorie konnte dadurch ganz verschwinden, wenn dieselbe Einheit sowohl die
        höchste Belastung als auch den besten 20-Minuten-Wert hatte.
        """
        if not act:
            return
        act_id = act.get("id")
        if act_id in seen:
            existing = seen[act_id]
            if reason not in existing["reason"]:
                existing["reason"] += f" · {reason}"
                existing["detail"] += f" · {detail}"
            return

        entry = {
            "id": act_id, "date": str(act.get("date", ""))[:10],
            "name": act.get("name", "Unbenannt"), "sport": act.get("sport", "cycling"),
            "reason": reason, "detail": detail,
        }
        seen[act_id] = entry
        picks.append(entry)

    by_tss = [a for a in candidates if metric(a, "training_stress_score")]
    if by_tss:
        top = max(by_tss, key=lambda a: metric(a, "training_stress_score"))
        add(top, "Höchste Belastung", f"TSS {metric(top, 'training_stress_score')}")

    by_20min = [a for a in candidates if best_20min(a)]
    if by_20min:
        top = max(by_20min, key=best_20min)
        add(top, "Bester 20-Minuten-Wert", f"{best_20min(top)} W")

    by_duration = [a for a in candidates if metric(a, "duration_sec")]
    if by_duration:
        top = max(by_duration, key=lambda a: metric(a, "duration_sec"))
        add(top, "Längste Einheit", format_duration(metric(top, "duration_sec")))

    by_ef = [a for a in candidates if is_endurance_session(a)]
    if by_ef:
        top = max(by_ef, key=lambda a: metric(a, "efficiency_factor"))
        add(top, "Beste aerobe Effizienz", f"EF {metric(top, 'efficiency_factor'):.2f}")

    # Auffüllen mit den belastungsstärksten Einheiten, bis das Limit erreicht ist.
    # Bereits ausgewählte werden übersprungen, statt eine zusätzliche, nichtssagende
    # Begründung angehängt zu bekommen.
    for act in sorted(by_tss, key=lambda a: metric(a, "training_stress_score"), reverse=True):
        if len(picks) >= limit:
            break
        if act.get("id") in seen:
            continue
        add(act, "Hohe Belastung", f"TSS {metric(act, 'training_stress_score')}")

    return picks[:limit]


def aggregate_wellness_monthly(wellness_map: dict) -> dict:
    """Verdichtet tägliche Erholungsdaten zu Monatswerten.

    Tägliche HRV-Rohwerte schwanken stark und sind für eine KI kaum interpretierbar.
    Mittelwert samt Spannweite trägt die Aussage, kostet aber einen Bruchteil.
    """
    if not wellness_map:
        return {}

    by_month = {}
    for date, record in sorted(wellness_map.items()):
        by_month.setdefault(str(date)[:7], []).append((date, record))

    aggregated = {}
    for month, entries in by_month.items():
        records = [r for _, r in entries if isinstance(r, dict)]
        if not records:
            continue
        hrv_values = [r.get("hrv") for r in records if _is_num(r.get("hrv"))]
        form_records = [r for r in records if r.get("ctl_fitness") is not None]
        last = form_records[-1] if form_records else records[-1]

        aggregated[month] = {
            "days": len(records),
            "hrv_mean": _mean(hrv_values),
            "hrv_min": min(hrv_values) if hrv_values else None,
            "hrv_max": max(hrv_values) if hrv_values else None,
            "resting_hr_mean": _mean(r.get("resting_hr") for r in records),
            "sleep_hours_mean": _mean(r.get("sleep_hours") for r in records),
            "sleep_score_mean": _mean(r.get("sleep_score") for r in records),
            "stress_mean": _mean(r.get("stress") for r in records),
            "weight_mean": _mean(r.get("weight_kg") for r in records),
            "body_fat_mean": _mean(r.get("body_fat_pct") for r in records),
            "ctl_fitness": last.get("ctl_fitness"),
            "atl_fatigue": last.get("atl_fatigue"),
            "form_tsb": last.get("form_tsb"),
        }

    return aggregated


def _calendar_window(days: list, end_date: str, length_days: int, field: str,
                     offset_days: int = 0) -> list:
    """Werte eines Feldes aus den `length_days` Kalendertagen vor `end_date`.

    Nach Kalendertagen, nicht nach Zeilen: Fehlen Tage (Uhr nicht getragen),
    reichte das Fenster sonst unbemerkt weiter zurück.
    """
    from datetime import datetime, timedelta
    try:
        end = datetime.strptime(str(end_date)[:10], "%Y-%m-%d") - timedelta(days=offset_days)
    except ValueError:
        return []
    first = (end - timedelta(days=length_days)).strftime("%Y-%m-%d")
    last = end.strftime("%Y-%m-%d")
    return [r.get(field) for d, r in days
            if first <= str(d)[:10] < last and _is_num(r.get(field))]


def detect_wellness_anomalies(wellness_map: dict, limit: int = 25) -> list:
    """Einzeltage mit HRV unter rollierender Baseline − 1 SD (30 Kalendertage davor).

    Liefert die `limit` deutlichsten Tage chronologisch; die Gesamtzahl liefert
    `count_wellness_anomalies`. Bauartbedingt trifft die Regel etwa jeden sechsten
    Tag; aussagekräftiger ist der 7-Tage-Trend (`hrv_trend_phases`).
    """
    anomalies = _all_wellness_anomalies(wellness_map)
    # Die deutlichsten Abweichungen zuerst, danach wieder chronologisch ausgeben.
    anomalies.sort(key=lambda a: a["deviation_pct"])
    return sorted(anomalies[:limit], key=lambda a: a["date"])


def count_wellness_anomalies(wellness_map: dict) -> int:
    return len(_all_wellness_anomalies(wellness_map))


def _all_wellness_anomalies(wellness_map: dict) -> list:
    if not wellness_map:
        return []

    days = sorted(wellness_map.items())
    anomalies = []

    for date, record in days:
        hrv = record.get("hrv")
        if not isinstance(hrv, (int, float)):
            continue

        window = _calendar_window(days, date, WELLNESS_BASELINE_WINDOW_DAYS, "hrv")
        if len(window) < WELLNESS_BASELINE_MIN_DAYS:
            continue

        baseline = _mean(window)
        spread = _stdev(window)
        if baseline is None or not spread:
            continue

        if hrv < baseline - spread:
            anomalies.append({
                "date": date,
                "hrv": round(hrv, 1),
                "baseline": round(baseline, 1),
                "deviation_pct": round((hrv - baseline) / baseline * 100.0, 1),
                "resting_hr": record.get("resting_hr"),
                "sleep_hours": record.get("sleep_hours"),
                "comments": record.get("comments"),
            })
    return anomalies


# HRV-Trend nach Plews et al. 2012 (doi:10.1007/s00421-012-2354-4) und dem
# AIS-Leitfaden: 7-Tage-Mittel des natürlichen Logarithmus von rMSSD gegen die
# eigene Baseline. Ein Einzeltag schwankt zu stark für eine Aussage.
HRV_TREND_DAYS = 7
HRV_TREND_MIN_VALUES = 4


def hrv_trend_phases(wellness_map: dict) -> list:
    """Zusammenhängende Phasen, in denen das 7-Tage-Mittel von ln rMSSD unter der
    Baseline − 1 SD liegt.

    Baseline: Mittel und Standardabweichung der täglichen ln-rMSSD-Werte in den 30
    Kalendertagen vor dem 7-Tage-Fenster. Gibt je Phase von, bis, Tage, den
    tiefsten 7-Tage-Wert (zurückgerechnet in ms) und die Baseline (ms) zurück.
    """
    import math
    from datetime import datetime, timedelta
    if not wellness_map:
        return []
    days = sorted((d, r) for d, r in wellness_map.items() if isinstance(r, dict))
    ln_days = [(d, {"ln": math.log(r["hrv"])}) for d, r in days
               if _is_num(r.get("hrv")) and r["hrv"] > 0]
    flagged = []
    for date, _ in ln_days:
        nxt = (datetime.strptime(str(date)[:10], "%Y-%m-%d") + timedelta(days=1)).strftime("%Y-%m-%d")
        week = _calendar_window(ln_days, nxt, HRV_TREND_DAYS, "ln")
        if len(week) < HRV_TREND_MIN_VALUES:
            continue
        base = _calendar_window(ln_days, nxt, WELLNESS_BASELINE_WINDOW_DAYS, "ln",
                                offset_days=HRV_TREND_DAYS)
        if len(base) < WELLNESS_BASELINE_MIN_DAYS:
            continue
        mean, spread = _mean(base), _stdev(base)
        roll = _mean(week)
        if spread and roll < mean - spread:
            flagged.append((str(date)[:10], roll, mean))

    phases = []
    for date, roll, mean in flagged:
        if phases:
            last_end = datetime.strptime(phases[-1]["to"], "%Y-%m-%d")
            if datetime.strptime(date, "%Y-%m-%d") - last_end <= timedelta(days=1):
                ph = phases[-1]
                ph["to"] = date
                ph["days"] += 1
                if roll < ph["_roll"]:
                    ph["_roll"], ph["_mean"] = roll, mean
                continue
        phases.append({"from": date, "to": date, "days": 1, "_roll": roll, "_mean": mean})
    for ph in phases:
        roll, mean = ph.pop("_roll"), ph.pop("_mean")
        ph["lowest_ms"] = round(math.exp(roll), 1)
        ph["baseline_ms"] = round(math.exp(mean), 1)
        ph["deviation_pct"] = round((math.exp(roll) / math.exp(mean) - 1) * 100.0, 1)
    return phases


def wellness_baseline(wellness_map: dict, before_date: str, field: str = "hrv",
                      window_days: int = WELLNESS_BASELINE_WINDOW_DAYS) -> dict:
    """Baseline eines Wellness-Feldes für die Tage vor `before_date`."""
    if not wellness_map or not before_date:
        return {}

    # Kalendertage statt Zeilen (siehe _calendar_window).
    values = _calendar_window(sorted(wellness_map.items()), before_date, window_days, field)

    if len(values) < WELLNESS_BASELINE_MIN_DAYS:
        return {}
    return {"mean": _mean(values), "stdev": _stdev(values), "days": len(values)}


def _normalize_series_point(p: dict) -> dict:
    """Vereinheitlicht Zeitreihen-Stützpunkte aus downsample_series / downsample_pace_series
    ('t_min', 'avg_w', 'avg_hr', 'pace_sec_per_km') und Kurzform ('t', 'w', 'hr', 'pace')
    auf das einheitliche Schema {'t': sekunden, 'w': ..., 'hr': ..., 'pace': ...}."""
    out = {}
    if "t" in p:
        out["t"] = int(round(p["t"])) if _is_num(p["t"]) else p["t"]
    elif "t_min" in p:
        out["t"] = int(round(p["t_min"] * 60.0)) if _is_num(p["t_min"]) else None
    else:
        out["t"] = None

    w = p.get("w") if _is_num(p.get("w")) else p.get("avg_w")
    if _is_num(w):
        out["w"] = int(round(w))

    hr = p.get("hr") if _is_num(p.get("hr")) else p.get("avg_hr")
    if _is_num(hr):
        out["hr"] = int(round(hr))

    pace = p.get("pace") if _is_num(p.get("pace")) else p.get("pace_sec_per_km")
    if _is_num(pace):
        out["pace"] = int(round(pace))

    return out


def condense_series(series: list, max_points: int = 60) -> list:
    """Verdichtet eine bereits downgesampelte Zeitreihe auf wenige Stützpunkte.

    Die gespeicherte Reihe umfasst bis zu 500 Punkte — als Tabelle im Markdown wäre
    das unverhältnismässig teuer. ~60 Punkte genügen, um Verlauf, Einbrüche und
    Herzfrequenz-Drift sichtbar zu machen.
    """
    points = [_normalize_series_point(p) for p in (series or []) if isinstance(p, dict)]
    if not points or max_points <= 0:
        return []
    if len(points) <= max_points:
        return points

    bucket = len(points) / float(max_points)
    condensed = []
    for i in range(max_points):
        chunk = points[int(i * bucket):max(int((i + 1) * bucket), int(i * bucket) + 1)]
        if not chunk:
            continue
        merged = {"t": chunk[0].get("t")}
        for key in ("w", "hr", "pace"):
            values = [p.get(key) for p in chunk if _is_num(p.get(key))]
            if values:
                merged[key] = int(round(sum(values) / len(values)))
        condensed.append(merged)
    return condensed


def build_reference_context(activity: dict, history_activities: list, days: int = 90) -> dict:
    """Ordnet eine Einheit in die vorangegangenen `days` Tage ein.

    Ohne Bezugsgrösse ist „NP 248 W" für eine KI nicht bewertbar. Der Historien-Cache
    enthält genau diese Referenz. Gibt ein leeres Dict zurück, wenn keine
    Vergleichsdaten vorliegen — der Block entfällt dann ersatzlos.
    """
    if not activity or not history_activities:
        return {}

    act_date = str(activity.get("date", ""))[:10]
    if len(act_date) != 10:
        return {}

    from datetime import datetime, timedelta
    try:
        cutoff = (datetime.strptime(act_date, "%Y-%m-%d") - timedelta(days=days)).strftime("%Y-%m-%d")
    except ValueError:
        return {}

    sport = activity.get("sport", "cycling")
    peers = [a for a in history_activities
             if isinstance(a, dict) and a.get("sport") == sport
             and str(a.get("id")) != str(activity.get("id"))
             and cutoff <= str(a.get("date", ""))[:10] < act_date]
    if not peers:
        return {}

    curve_key = "pace_curve" if sport == "running" else "power_curve"
    lower_is_better = (sport == "running")
    own_curve = (activity.get("deep_analysis") or {}).get(curve_key) or {}

    curve_rows = []
    for label in (PACE_DISPLAY_DURATIONS if lower_is_better else MMP_DISPLAY_DURATIONS):
        own = own_curve.get(label)
        best, best_date = None, None
        for peer in peers:
            value = ((peer.get("deep_analysis") or {}).get(curve_key) or {}).get(label)
            if not isinstance(value, (int, float)):
                continue
            if best is None or (value < best if lower_is_better else value > best):
                best, best_date = value, str(peer.get("date", ""))[:10]
        if own is None and best is None:
            continue
        curve_rows.append({"duration": label, "own": own, "best": best, "best_date": best_date})

    sm = activity.get("session_metrics") or {}
    peer_metrics = [p.get("session_metrics") or {} for p in peers]

    def rank_of(value, key, higher_better=True):
        """1 = bester Wert im Referenzzeitraum."""
        if value is None:
            return None
        others = [m.get(key) for m in peer_metrics if isinstance(m.get(key), (int, float))]
        if not others:
            return None
        better = sum(1 for o in others if (o > value if higher_better else o < value))
        return better + 1

    return {
        "days": days,
        "sessions": len(peers),
        "sport": sport,
        "curve": curve_rows,
        "tss": {"own": sm.get("training_stress_score"),
                "mean": _mean(m.get("training_stress_score") for m in peer_metrics),
                "rank": rank_of(sm.get("training_stress_score"), "training_stress_score")},
        "efficiency_factor": {"own": sm.get("efficiency_factor"),
                              "mean": _mean(m.get("efficiency_factor") for m in peer_metrics),
                              "rank": rank_of(sm.get("efficiency_factor"), "efficiency_factor")},
        "duration_sec": {"own": sm.get("duration_sec"),
                         "mean": _mean(m.get("duration_sec") for m in peer_metrics),
                         "rank": rank_of(sm.get("duration_sec"), "duration_sec")},
    }


# Standard-Leistungszonen von Intervals.icu (Obergrenzen in % FTP, Coggan-Schema):
# Z1 Erholung ≤55, Z2 Grundlage ≤75, Z3 Tempo ≤90, Z4 Schwelle ≤105, Z5 VO2max ≤120,
# Z6 anaerob ≤150, Z7 neuromuskulär darüber.
DEFAULT_POWER_ZONES_PCT = (55, 75, 90, 105, 120, 150, 999)
POWER_ZONE_CLASSES = ("Grundlage", "Grundlage", "Tempo", "Schwelle", "VO2max",
                      "Anaerob", "Sprint / Neuromuskulär")
# Sweetspot-Band (Zusatzzone „SS“, überlappt Z3/Z4), Intervals.icu-Standard in % FTP.
# Aus den eigenen Daten bestätigt (bester Abgleich der SS-Zeiten von 50 Einheiten).
DEFAULT_SWEET_SPOT_PCT = (84, 97)
# Lauf: Klassengrenzen in % der Schwellengeschwindigkeit (Intervals.icu-Standard der
# Pace-Zonen: Z3 bis 94,3, Z4/Z5a bis 103,4, Z5b bis 111,5).
DEFAULT_RUN_CLASS_PCT = (94.3, 103.4, 111.5)


def _zone_bounds_pct(values, expected_len: int):
    try:
        bounds = [float(v) for v in values or []]
    except (TypeError, ValueError):
        return None
    if len(bounds) != expected_len or bounds != sorted(bounds):
        return None
    return bounds


def classify_effort(effort: dict, ftp: int = None, threshold_speed: float = None,
                    zones: dict = None) -> str:
    """Ordnet eine erkannte Belastungsspitze einer Trainingsart zu.

    Rad: über die eigenen Leistungszonen (% FTP aus den Intervals.icu-Einstellungen,
    sonst Standard) und das Sweetspot-Band. Die frühere feste Einteilung nannte
    98–102 % FTP „Sweetspot/Tempo“, 106–117 % „Schwelle“ und alles über 120 %
    „VO2max“; an echten Daten traf das 28 % der Efforts falsch.

    Lauf: über das Verhältnis zur Schwellengeschwindigkeit, die Dauer zählt nur
    für „Sprint“ (bis 60 s). Früher entschied allein die Dauer.

    `zones` ist der Sportteil des Profils (power_zones, sweet_spot_pct, pace_zones).
    """
    duration = effort.get("duration_sec") or 0
    zones = zones or {}

    if "avg_pace_sec_per_km" in effort:
        pct = effort.get("intensity_pct")
        if not _is_num(pct):
            pace = effort.get("avg_pace_sec_per_km")
            if threshold_speed and _is_num(pace) and pace > 0:
                pct = (1000.0 / pace) / threshold_speed * 100.0
            else:
                return "Belastung"
        pace_bounds = _zone_bounds_pct(zones.get("pace_zones"), 7)
        tempo_up, thr_up, vo2_up = ((pace_bounds[2], pace_bounds[4], pace_bounds[5])
                                    if pace_bounds else DEFAULT_RUN_CLASS_PCT)
        if pct > vo2_up:
            return "Sprint" if duration <= 60 else "Anaerob"
        if pct > thr_up:
            return "VO2max"
        if pct > tempo_up:
            return "Schwelle"
        return "Tempo"

    power = effort.get("avg_power")
    if not (ftp and power):
        return "Belastung"

    pct = power / float(ftp) * 100.0
    ss = zones.get("sweet_spot_pct") or DEFAULT_SWEET_SPOT_PCT
    try:
        ss_low, ss_high = float(ss[0]), float(ss[1])
    except (TypeError, ValueError, IndexError):
        ss_low, ss_high = DEFAULT_SWEET_SPOT_PCT
    if ss_low <= pct <= ss_high:
        return "Sweetspot"

    bounds = _zone_bounds_pct(zones.get("power_zones"), 7) or list(DEFAULT_POWER_ZONES_PCT)
    for upper, label in zip(bounds, POWER_ZONE_CLASSES):
        if pct <= upper:
            return label
    return POWER_ZONE_CLASSES[-1]


def _sweet_spot_range_text(sport_profile: dict, ftp) -> str:
    """„84–97 % FTP (244–281 W)“ für die SS-Zeile der Zonentabelle."""
    ss = (sport_profile or {}).get("sweet_spot_pct") or DEFAULT_SWEET_SPOT_PCT
    try:
        low, high = float(ss[0]), float(ss[1])
    except (TypeError, ValueError, IndexError):
        return ""
    text = f"*Sweetspot {low:g}–{high:g} % FTP"
    if ftp:
        text += f" ({low * ftp / 100:.0f}–{high * ftp / 100:.0f} W)"
    return text + ", überlappt Z3/Z4*"


MANUAL_SOURCE = "Profileintrag"


def _fmt_day_weight(record: dict) -> str:
    """Gewicht eines Tages für Tabellen; an Wiegetagen mit Körperfett markiert."""
    weight = (record or {}).get("weight_kg")
    if not weight:
        return "-"
    fat = record.get("body_fat_pct")
    return f"{weight:.1f} kg (gewogen, KF {fat:.1f} %)" if fat else f"{weight:.1f} kg"


def _md_athlete_profile(profile: dict) -> list:
    """Profilkopf für Quick-Export und Historie — alle Werte mit Stand und Quelle.

    Die Werte kommen tagesaktuell aus Intervals.icu. Eingetragene Rückfallwerte
    werden als „Profileintrag" gekennzeichnet, fehlende als „-" ausgegeben — die KI
    soll nie eine erfundene Zahl für gemessen halten.
    """
    profile = profile if isinstance(profile, dict) else {}
    cyc = profile.get("cycling") or {}
    run = profile.get("running") or {}
    body = profile.get("body") or {}
    sources = profile.get("sources") or {}
    weight = cyc.get("weight_kg") or run.get("weight_kg")

    def manual(key):
        return " *(Profileintrag)*" if sources.get(key) == MANUAL_SOURCE else ""

    def per_kg(watts):
        return f" ({watts / weight:.2f} W/kg)" if (watts and weight) else ""

    md = []

    # Gewicht mit Stand, Messdichte und Trend
    if weight:
        parts = [f"**{weight:.1f} kg**"]
        if body.get("weight_date"):
            if body.get("weight_measured"):
                parts.append(f"gewogen am {body['weight_date']}")
            else:
                last = body.get("last_weigh_in_date")
                parts.append(f"Stand {body['weight_date']}"
                             + (f", zuletzt gewogen am {last}" if last else ""))
        if body.get("body_fat_pct"):
            parts.append(f"Körperfett {body['body_fat_pct']:.1f} %")
        trend = []
        if body.get("weight_avg_7d"):
            trend.append(f"Ø 7 Tage {body['weight_avg_7d']:.1f} kg (Wiegetage)")
        if body.get("weight_avg_28d"):
            trend.append(f"Ø 28 Tage {body['weight_avg_28d']:.1f} kg (Wiegetage)")
        if body.get("weight_change_28d") is not None:
            trend.append(f"Veränderung 28 Tage {body['weight_change_28d']:+.1f} kg")
        if body.get("weigh_ins_28d") is not None:
            trend.append(f"{body['weigh_ins_28d']} Wiegetage in 28 Tagen")
        line = "- **Gewicht**: " + ", ".join(parts)
        if trend:
            line += " | " + " | ".join(trend)
        if sources.get("weight"):
            line += f" — *Quelle: {sources['weight']}*"
        md.append(line)
    else:
        md.append("- **Gewicht**: - *(kein Wert in Intervals.icu)*")

    # Allgemeine Werte
    age = cyc.get("age") or run.get("age")
    max_hr = cyc.get("max_hr") or run.get("max_hr")
    vo2 = cyc.get("vo2max")
    vo2_str = "-"
    if vo2:
        vo2_str = f"{vo2:g}"
        if body.get("vo2max_date") and sources.get("vo2max") != MANUAL_SOURCE:
            vo2_str += f" (Garmin-Schätzung vom {body['vo2max_date']})"
        vo2_str += manual("vo2max")
    md.append(f"- **Allgemein**: Alter: {age or '-'}{manual('age') if age else ''} "
              f"| Max HF: {f'{max_hr} bpm' if max_hr else '-'}{manual('max_hr') if max_hr else ''} "
              f"| VO2max: {vo2_str}")

    # Rad: beide FTP-Werte mit W/kg
    ftp_out, ftp_in = cyc.get("ftp_outdoor"), cyc.get("ftp_indoor")
    if ftp_out or ftp_in or cyc.get("ftp"):
        parts = []
        if ftp_out:
            parts.append(f"FTP draussen: {ftp_out} W{per_kg(ftp_out)}")
        if ftp_in:
            parts.append(f"FTP drinnen (Rolle): {ftp_in} W{per_kg(ftp_in)}")
        if not (ftp_out or ftp_in):
            parts.append(f"FTP: {cyc['ftp']} W{per_kg(cyc['ftp'])}")
        if cyc.get("w_prime"):
            parts.append(f"W′: {cyc['w_prime'] / 1000.0:.1f} kJ")
        if cyc.get("p_max"):
            parts.append(f"Pmax: {cyc['p_max']} W")
        parts.append(f"LTHR: {cyc.get('lthr') or '-'} bpm")
        md.append("- **Rad**: " + " | ".join(parts))

    if run.get("threshold_pace_sec_per_km") or run.get("run_ftp"):
        p_sec = run.get("threshold_pace_sec_per_km")
        p_str = f"{p_sec // 60}:{p_sec % 60:02d}/km" if p_sec else "-"
        run_ftp = run.get("run_ftp")
        md.append(f"- **Lauf**: Schwellen-Pace: {p_str} | Lauf-FTP: "
                  f"{f'{run_ftp} W{per_kg(run_ftp)}' if run_ftp else '-'} "
                  f"| LTHR: {run.get('lthr') or '-'} bpm")

    md.append("*Tagesaktuell aus Intervals.icu gezogen. Je Einheit gelten FTP und Gewicht "
              "des Trainingstags (auf der Rolle die Indoor-FTP).*")
    return md


def build_weight_progression(activities: list, wellness_map: dict = None) -> dict:
    """Gewicht und Leistungsgewicht je Monat.

    - Gewicht: Monatsmittel, Spanne und Wiegetage aus den Wellness-Daten.
    - FTP draussen/drinnen: letzter Wert des Monats aus den Einheiten selbst
      (`icu_ftp` am Trainingstag) — ohne Rückgriff auf das heutige Profil, sonst
      würde die Historie rückwirkend umgeschrieben.
    - Beste 5- und 20-min-Leistung in W/kg, je Einheit mit ihrem Tagesgewicht.
    """
    months = {}

    def entry(month):
        return months.setdefault(month, {"weights": [], "fat": [], "weigh_ins": 0,
                                         "ftp_outdoor": None, "ftp_indoor": None,
                                         "wkg_5min": None, "wkg_20min": None})

    for day, rec in sorted((wellness_map or {}).items()):
        if not isinstance(rec, dict):
            continue
        e = entry(str(day)[:7])
        if rec.get("weight_kg"):
            e["weights"].append(rec["weight_kg"])
        if rec.get("body_fat_pct"):
            e["weigh_ins"] += 1
            e["fat"].append(rec["body_fat_pct"])

    for month, acts in group_by_month(activities).items():
        rides = sorted((a for a in acts if a.get("sport") != "running"),
                       key=lambda a: str(a.get("date", "")))
        if not rides:
            continue
        e = entry(month)
        for act in rides:
            own_ftp = safe_cast((act.get("session_metrics") or {}).get("ftp_w"), int)
            if own_ftp:
                e["ftp_indoor" if _is_indoor(act) else "ftp_outdoor"] = own_ftp
            curve = (act.get("deep_analysis") or {}).get("power_curve") or {}
            weight = activity_weight(act, None, wellness_map) if curve else None
            if not weight:
                continue
            for label, key in (("5min", "wkg_5min"), ("20min", "wkg_20min")):
                value = curve.get(label)
                if isinstance(value, (int, float)):
                    e[key] = max(e[key] or 0, round(value / weight, 2))

    rides_months = {m for m, acts in group_by_month(activities).items()
                    if any(a.get("sport") != "running" for a in acts)}
    result, previous = {}, None
    for month in sorted(months):
        e = months[month]
        # Randmonat des Abrufzeitraums (ein paar Wellness-Tage, keine Einheit):
        # ein Monatsmittel aus einem Tag wäre irreführend.
        if month not in rides_months and len(e["weights"]) < 7:
            continue
        mean_w = round(_mean(e["weights"]), 2) if e["weights"] else None
        result[month] = {
            "weight_mean": mean_w,
            "weight_min": min(e["weights"]) if e["weights"] else None,
            "weight_max": max(e["weights"]) if e["weights"] else None,
            "weight_delta": round(mean_w - previous, 2) if (mean_w and previous) else None,
            "weigh_ins": e["weigh_ins"],
            "body_fat_mean": round(_mean(e["fat"]), 1) if e["fat"] else None,
            "ftp_outdoor": e["ftp_outdoor"],
            "ftp_indoor": e["ftp_indoor"],
            "ftp_wkg_outdoor": round(e["ftp_outdoor"] / mean_w, 2) if (e["ftp_outdoor"] and mean_w) else None,
            "ftp_wkg_indoor": round(e["ftp_indoor"] / mean_w, 2) if (e["ftp_indoor"] and mean_w) else None,
            "wkg_5min": e["wkg_5min"],
            "wkg_20min": e["wkg_20min"],
        }
        if mean_w:
            previous = mean_w
    return result


def _md_weight_progression(progression: dict) -> list:
    if not progression or not any(e.get("weight_mean") for e in progression.values()):
        return []

    def num(value, fmt):
        return fmt.format(value) if value is not None else "-"

    def pair(a, b, fmt):
        if a is None and b is None:
            return "-"
        return f"{num(a, fmt)} / {num(b, fmt)}"

    md = ["\n## ⚖️ Gewicht & Leistungsgewicht (Monatswerte)\n",
          "*Gewicht aus Intervals.icu Wellness (Withings-Waage). Tage ohne Wiegen füllt der "
          "Sync mit dem letzten Wert auf — die Messdichte zeigt die Spalte „Wiegetage\" "
          "(Tage mit Körperfettmessung). FTP je Monat ist der zuletzt gültige Wert aus den "
          "Einheiten selbst; W/kg der Bestleistungen mit dem Gewicht am Tag der Einheit, "
          "FTP-W/kg mit dem Ø Gewicht des Monats.*\n",
          "| Monat | Ø Gewicht | Spanne | Δ Vormonat | Wiegetage | Ø Körperfett "
          "| FTP draussen / drinnen | FTP-W/kg draussen / drinnen | Best 5 min W/kg | Best 20 min W/kg |",
          "| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |"]
    for month, e in progression.items():
        spread = (f"{e['weight_min']:.1f}–{e['weight_max']:.1f}"
                  if e.get("weight_min") is not None else "-")
        delta = f"{e['weight_delta']:+.1f} kg" if e.get("weight_delta") is not None else "-"
        md.append(f"| {month} | {num(e.get('weight_mean'), '{:.1f} kg')} | {spread} | {delta} "
                  f"| {e.get('weigh_ins') or 0} | {num(e.get('body_fat_mean'), '{:.1f} %')} "
                  f"| {pair(e.get('ftp_outdoor'), e.get('ftp_indoor'), '{} W')} "
                  f"| {pair(e.get('ftp_wkg_outdoor'), e.get('ftp_wkg_indoor'), '{:.2f}')} "
                  f"| {num(e.get('wkg_5min'), '{:.2f}')} | {num(e.get('wkg_20min'), '{:.2f}')} |")
    return md


def build_history_markdown(activities_list: list, profile: dict, wellness_map: dict = None,
                           recent_days: int = 60) -> str:
    """Markdown-Historie mit vorberechneten Trends für Google NotebookLM & Gemini.

    Die Einzelaktivitäten erscheinen nur noch für die letzten `recent_days` Tage im
    Detail; ältere Einheiten gehen in die Monatsauswertungen ein. Der Bericht ist
    dadurch deutlich kompakter *und* aussagekräftiger als die frühere flache Liste,
    weil die Trendvergleiche fertig gerechnet vorliegen.
    """
    sorted_activities = sorted(activities_list or [], key=lambda x: x.get("date", ""), reverse=True)
    cyc = profile.get("cycling", {}) if isinstance(profile, dict) else {}
    run = profile.get("running", {}) if isinstance(profile, dict) else {}
    weight = cyc.get("weight_kg") or run.get("weight_kg")

    md = []
    md.append("# 🚴 Intervals.icu Trainings- & Erholungs-Historie (KI-Kalibrierung)")
    md.append("*Generiert für Google NotebookLM / Gemini*\n")

    # 1. Athleten-Profil
    md.append("## 👤 Athleten-Profil (tagesaktuell)")
    md.extend(_md_athlete_profile(profile))

    md.extend(_history_reading_guide())

    # 2. Bestwerte-Entwicklung
    md.extend(_md_mmp_progression(build_mmp_progression(sorted_activities, weight, wellness_map),
                                  weight))

    # 2b. Gewicht & Leistungsgewicht
    md.extend(_md_weight_progression(build_weight_progression(sorted_activities, wellness_map)))

    # 3. Aerobe Effizienz
    md.extend(_md_efficiency_trend(build_efficiency_trend(sorted_activities)))

    # 4. Belastungsbilanz & Zonen
    md.extend(_md_load_balance(build_load_balance(sorted_activities, wellness_map)))
    md.extend(_md_zone_distribution(build_zone_distribution(sorted_activities)))

    # 5. Schlüsseleinheiten
    md.extend(_md_key_sessions(select_key_sessions(sorted_activities)))

    # 6. Einheiten im Detail (nur der jüngste Zeitraum)
    md.extend(_md_recent_activities(sorted_activities, recent_days))

    # 7. Erholung verdichtet
    md.extend(_md_wellness_summary(wellness_map))

    return "\n".join(md) + "\n"


def _history_reading_guide() -> list:
    """Kurze Anleitung, wie die abgeleiteten Kennzahlen zu lesen sind."""
    return [
        "\n## 🧭 Lesehilfe für die Analyse\n",
        "- **Bestwerte-Kurve (MMP)**: höchste Durchschnittsleistung über die jeweilige Dauer. "
        "Steigende Werte über die Monate = Leistungszuwachs. Kurze Dauern zeigen "
        "Spritzigkeit, 20–60 min die Ausdauerleistung.",
        "- **Effizienzfaktor (EF = NP/HF)**: Leistung je Herzschlag. Steigt der Wert bei "
        "gleicher Herzfrequenz, hat sich die Grundlagenausdauer verbessert. Nur über "
        "vergleichbare Grundlagen-Einheiten gemittelt.",
        "- **Entkopplung**: Auseinanderdriften von Leistung und Herzfrequenz im Verlauf. "
        "Als Fitness-Signal nur bei **gleichmässig gefahrenen** Einheiten deutbar — dort "
        "gilt unter ~5 % als gute aerobe Haltbarkeit. Bei wechselnder Leistung "
        "(Gruppenausfahrt, Rennen, Hitze) sind hohe Werte zu **erwarten** und beschreiben "
        "den Verlauf der Fahrt, nicht den Zustand des Athleten. Nur extreme negative "
        "Werte deuten auf einen Zusammenbruch der Metrik bei sehr niedriger Intensität hin.",
        "- **CTL/ATL/TSB**: Fitness, Ermüdung, Form. TSB deutlich negativ = ermüdet, "
        "deutlich positiv = ausgeruht bis untertrainiert.",
        "- **Zonenverteilung**: Anteil der Trainingszeit je Intensitätsbereich — zeigt, ob "
        "polarisiert oder im mittleren Bereich trainiert wurde.",
        "- **Datenbasis beachten**: Monate mit wenigen Einheiten (Spalte „n\") sind "
        "statistisch unsicher und sollten nicht überinterpretiert werden.",
        "- **Gewicht & W/kg**: Das Gewicht kommt täglich von der Withings-Waage. Nicht "
        "gewogene Tage übernimmt der Sync vom Vortag, echte Messungen erkennt man am "
        "Körperfettwert. Tagesschwankungen von ±1 kg sind normal (Wasser, Glykogen) — "
        "aussagekräftig ist der Trend über Wochen. W/kg einzelner Einheiten und der "
        "Bestleistungen ist mit dem Gewicht des jeweiligen Tages gerechnet, die FTP-W/kg "
        "je Monat mit dem Monatsmittel des Gewichts; die 7- und 28-Tage-Mittel im Profil "
        "nur über echte Wiegetage.",
        "- **Grundlagen-Einheiten** (Effizienz-Trend): mindestens 45 min und IF ≤ 0,75 "
        "(Obergrenze Coggan-Z2); Einheiten ohne IF zählen nicht. Die Plausibilitätsgrenze "
        "der Entkopplung (±50 %) und die Schwelle „auffällig“ (15 %) sind Faustregeln "
        "der App.",
        "- **Polarisationsindex (PI)**: nach Treff et al. 2019 aus den Leistungszonen des "
        "Monats im 3-Zonen-Modell (Z1+Z2 / Z3+Z4 / Z5–Z7). Über 2,0 gilt als "
        "polarisiert; 0 heisst, es gab keine Zeit über Z4.",
        "- **Form (TSB)**: Intervals.icu rechnet CTL − ATL mit den Werten des Tages, das "
        "Training des Tages ist also schon enthalten. **Rampenrate**: Änderung der CTL "
        "gegenüber 7 Tagen zuvor; als grober Richtwert gelten 5–8 Punkte je Woche als "
        "gut verträglich (Faustregel nach Friel).",
        "- **HRV**: Aussagekräftig sind Phasen, in denen das 7-Tage-Mittel von ln rMSSD "
        "unter der eigenen Baseline liegt (Plews et al. 2012); einzelne Tage schwanken "
        "stark.",
    ]


def _md_mmp_progression(progression: dict, weight: float = None) -> list:
    md = []

    cycling = progression.get("cycling", {})
    if cycling.get("months"):
        md.append("\n## 📈 Bestwerte-Entwicklung Rad (Mean Maximal Power)\n")
        md.append("| Monat | n | " + " | ".join(MMP_DISPLAY_DURATIONS) + " |")
        md.append("| :--- | :--- | " + " | ".join([":---"] * len(MMP_DISPLAY_DURATIONS)) + " |")

        for month, entry in cycling["months"].items():
            values = entry["values"]
            cells = [f"{values[d]} W" if d in values else "-" for d in MMP_DISPLAY_DURATIONS]
            md.append(f"| {month} | {entry['sessions']} | " + " | ".join(cells) + " |")

        season = cycling.get("season_best", {})
        if season:
            cells = [f"**{season[d]} W**" if d in season else "-" for d in MMP_DISPLAY_DURATIONS]
            md.append("| **Saison-Bestwert** | | " + " | ".join(cells) + " |")
            season_wkg = cycling.get("season_best_wkg") or {}
            if season_wkg:
                cells = [f"{season_wkg[d]:.2f}" if d in season_wkg else "-"
                         for d in MMP_DISPLAY_DURATIONS]
                md.append("| **Saison-Bestwert (W/kg, Gewicht am Tag der Einheit)** | | "
                          + " | ".join(cells) + " |")
            elif weight:
                cells = [f"{season[d] / weight:.2f}" if d in season else "-"
                         for d in MMP_DISPLAY_DURATIONS]
                md.append("| **Saison-Bestwert (W/kg)** | | " + " | ".join(cells) + " |")

    running = progression.get("running", {})
    if running.get("months"):
        md.append("\n## 📈 Bestwerte-Entwicklung Lauf (schnellste Pace)\n")
        md.append("| Monat | n | " + " | ".join(PACE_DISPLAY_DURATIONS) + " |")
        md.append("| :--- | :--- | " + " | ".join([":---"] * len(PACE_DISPLAY_DURATIONS)) + " |")

        for month, entry in running["months"].items():
            values = entry["values"]
            cells = [_fmt_pace(values[d]) if d in values else "-" for d in PACE_DISPLAY_DURATIONS]
            md.append(f"| {month} | {entry['sessions']} | " + " | ".join(cells) + " |")

        season = running.get("season_best", {})
        if season:
            cells = [f"**{_fmt_pace(season[d])}**" if d in season else "-"
                     for d in PACE_DISPLAY_DURATIONS]
            md.append("| **Saison-Bestwert** | | " + " | ".join(cells) + " |")

    return md


def _fmt_pace(sec_per_km) -> str:
    if not isinstance(sec_per_km, (int, float)) or sec_per_km <= 0:
        return "-"
    sec = int(round(sec_per_km))
    return f"{sec // 60}:{sec % 60:02d}/km"


def _md_efficiency_trend(trend: dict) -> list:
    if not trend:
        return []

    md = ["\n## 💚 Aerobe Effizienz & Entkopplung (nur Grundlagen-Einheiten)\n",
          "*Effizienz als Mittelwert, Entkopplung als Median mit Spannweite. Eine hohe "
          "Entkopplung ist kein Fehler: Bei wechselnder Leistung — Gruppenausfahrt, "
          "Rennen, Hitze — ist sie zu erwarten und beschreibt den Verlauf der Fahrt.*\n",
          "| Monat | Sport | n | Effizienz (NP/HF) | Entkopplung (Median, Spanne) | Ø HF | HF-Erholung |",
          "| :--- | :--- | :--- | :--- | :--- | :--- | :--- |"]

    notes = []

    for month, sports in trend.items():
        for sport, entry in sports.items():
            label = "🏃 Lauf" if sport == "running" else "🚴 Rad"
            ef = f"{entry['efficiency_factor']:.2f}" if entry.get("efficiency_factor") else "-"
            hr = f"{entry['avg_hr']:.0f}" if entry.get("avg_hr") else "-"
            hrr = f"{entry['hrr']:.0f} bpm" if entry.get("hrr") else "-"

            if entry.get("decoupling") is None:
                dec = "-"
            else:
                # Die Spanne macht sichtbar, ob ein Monat gleichmässig verlief oder
                # einzelne Einheiten deutlich abwichen — der Median allein verbirgt das.
                dec = (f"{entry['decoupling']:.1f}% "
                       f"({entry['decoupling_min']:.0f} bis {entry['decoupling_max']:+.0f})")

            md.append(f"| {month} | {label} | {entry['sessions']} | {ef} | {dec} | {hr} | {hrr} |")

            for value, date, name in entry.get("decoupling_notable") or []:
                # Richtung mitteilen: Positiv heisst, die Leistung fiel gegenüber der
                # Herzfrequenz ab; negativ heisst das Gegenteil. Beides ist bei
                # wechselnder Pacing-Struktur normal.
                reason = ("Leistung fiel im Verlauf gegenüber der Herzfrequenz ab"
                          if value > 0 else
                          "Leistung stieg im Verlauf gegenüber der Herzfrequenz")
                notes.append(f"- **{date}** · {str(name).replace('|', '-')}: "
                             f"{value:+.1f} % — {reason}")
            for value, date, name in entry.get("decoupling_discarded") or []:
                notes.append(f"- **{date}** · {str(name).replace('|', '-')}: "
                             f"{value:+.1f} % — nicht in den Monatswert eingerechnet "
                             f"(Metrik bei sehr niedriger Intensität nicht aussagekräftig)")

    if notes:
        md.append("\n### Einheiten mit auffälliger Entkopplung\n")
        md.extend(sorted(set(notes)))

    return md


def _md_load_balance(balance: dict) -> list:
    if not balance:
        return []

    md = ["\n## 📊 Belastungsbilanz je Monat\n",
          "*CTL, ATL und Form vom letzten Tag des Monats; Rampenrate als Ø der täglichen "
          "Werte (CTL heute minus CTL vor 7 Tagen).*\n",
          "| Monat | Einheiten | Rad / Lauf | Stunden | TSS | Distanz | Höhenmeter | CTL | ATL | Form (TSB) | Rampenrate (CTL/Woche) |",
          "| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |"]

    for month, entry in balance.items():
        hours = f"{entry['duration_sec'] / 3600.0:.1f} h"
        distance = f"{entry['distance_m'] / 1000.0:.0f} km" if entry.get("distance_m") else "-"
        elevation = f"{entry['elevation_gain_m']:.0f} m" if entry.get("elevation_gain_m") else "-"
        split = f"{entry['cycling_sessions']} / {entry['running_sessions']}"
        ctl = entry.get("ctl_fitness")
        atl = entry.get("atl_fatigue")
        tsb = entry.get("form_tsb")
        md.append(
            f"| {month} | {entry['sessions']} | {split} | {hours} | {entry['tss']} | {distance} | "
            f"{elevation} | {ctl if ctl is not None else '-'} | {atl if atl is not None else '-'} | "
            f"{tsb if tsb is not None else '-'} | {fmt_number(entry.get('ramp_rate'), '+.1f')} |")

    return md


def _md_zone_distribution(distribution: dict) -> list:
    if not distribution:
        return []

    zone_ids = sorted({z for entry in distribution.values()
                       for z in entry.get("hr_zones_sec", {})}, key=_zone_sort_key)
    if not zone_ids:
        return []

    md = ["\n## 🎯 Intensitätsverteilung je Monat\n",
          "*HF-Zonen: Anteil der Herzfrequenz-Zonen (alle Einheiten). Rad-Leistung "
          "3 Zonen: Z1+Z2 / Z3+Z4 / Z5–Z7 der summierten Leistungszonen. PI: "
          "Polarisationsindex nach Treff et al. 2019 aus diesen drei Anteilen; "
          "über 2,0 gilt als polarisiert, 0 heisst keine Zeit über Z4.*\n",
          "| Monat | " + " | ".join(f"HF {z}" for z in zone_ids)
          + " | Rad-Leistung 3 Zonen | PI (Leistung) |",
          "| :--- | " + " | ".join([":---"] * len(zone_ids)) + " | :--- | :--- |"]

    for month, entry in distribution.items():
        zones = entry.get("hr_zones_sec", {})
        total = sum(zones.values())
        if not total:
            continue
        cells = [f"{zones.get(z, 0) / total * 100:.0f}%" for z in zone_ids]
        three = entry.get("power_three_zone_pct")
        three_str = "/".join(f"{v:.0f}" for v in three) + " %" if three else "-"
        pol_val = entry.get("polarization_index")
        pol = f"{pol_val:.2f}" if pol_val is not None else "-"
        md.append(f"| {month} | " + " | ".join(cells) + f" | {three_str} | {pol} |")

    return md


def _md_key_sessions(sessions: list) -> list:
    if not sessions:
        return []

    md = ["\n## 🏅 Schlüsseleinheiten\n",
          "| Datum | Sport | Einheit | Bedeutung | Kennwert |",
          "| :--- | :--- | :--- | :--- | :--- |"]

    for entry in sessions:
        label = "🏃 Lauf" if entry.get("sport") == "running" else "🚴 Rad"
        name = str(entry.get("name", "")).replace("|", "-")
        md.append(f"| {entry['date']} | {label} | {name} | {entry['reason']} | {entry['detail']} |")

    return md


def _md_recent_activities(sorted_activities: list, recent_days: int) -> list:
    """Einzelzeilen nur für den jüngsten Zeitraum; ältere stecken in den Aggregaten."""
    if not sorted_activities:
        return []

    from datetime import datetime, timedelta
    newest = str(sorted_activities[0].get("date", ""))[:10]
    try:
        cutoff = (datetime.strptime(newest, "%Y-%m-%d") - timedelta(days=recent_days)).strftime("%Y-%m-%d")
    except ValueError:
        cutoff = ""

    recent = [a for a in sorted_activities if str(a.get("date", ""))[:10] >= cutoff]
    older = len(sorted_activities) - len(recent)
    if not recent:
        return []

    md = [f"\n## 🏋️ Einheiten im Detail (letzte {recent_days} Tage, {len(recent)} Einheiten)\n"]
    if older:
        md.append(f"*{older} ältere Einheiten sind in den Monatsauswertungen oben enthalten.*\n")

    md.append("| Datum | Sport | Einheit / Name | Dauer | Distanz | NP / Pace | Ø / Max HF | Ø TF / Drehmoment "
              "| Arbeit / KH | TSS | IF | EF | Entkopplung | HF-Erh. | Gefühl/RPE |")
    md.append("| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |")

    for act in recent:
        sm = act.get("session_metrics", {})
        date_str = str(act.get("date", ""))[:10]
        name = str(act.get("name", "Unbenannt")).replace("|", "-")
        sport_icon = "🏃 Lauf" if act.get("sport") == "running" else "🚴 Rad"
        dist_m = sm.get("distance_m")

        if act.get("sport") == "running":
            metric = _fmt_pace(sm.get("avg_pace_sec_per_km"))
        else:
            np_w = sm.get("norm_power") or sm.get("avg_power")
            metric = f"{np_w} W" if np_w else "-"

        raw_if = sm.get("intensity_factor")
        ef = sm.get("efficiency_factor")
        dec = sm.get("aerobic_decoupling")
        feel, rpe = sm.get("feel"), sm.get("perceived_exertion")
        feel_str = f"{feel if feel is not None else '-'}/{rpe if rpe is not None else '-'}" if (feel is not None or rpe is not None) else "-"
        tss_val = sm.get("training_stress_score")

        md.append(
            f"| {date_str} | {sport_icon} | {name} | {format_duration(sm.get('duration_sec'))} "
            f"| {f'{dist_m/1000.0:.1f} km' if dist_m else '-'} | {metric} | {_fmt_hr_pair(sm)} "
            f"| {_fmt_cadence_torque(sm, act.get('sport'))} | {_fmt_work_carbs(sm)} "
            f"| {tss_val if tss_val is not None else '-'} | {f'{raw_if:.2f}' if raw_if is not None else '-'} "
            f"| {f'{ef:.2f}' if ef is not None else '-'} | {f'{dec:.1f}%' if dec is not None else '-'} "
            f"| {sm.get('heart_rate_recovery') or '-'} | {feel_str} |")

    return md


def _md_wellness_summary(wellness_map: dict) -> list:
    """Monatsmittel plus auffällige Tage statt einer Zeile je Kalendertag."""
    monthly = aggregate_wellness_monthly(wellness_map)
    if not monthly:
        return []

    md = [f"\n## 🛌 Erholung & Form (Monatsmittel aus {len(wellness_map)} Tagen)\n",
          "| Monat | Tage | HRV Ø (min–max) | Ruhe-HF Ø | Schlaf Ø | Schlafscore | Stress Ø (1–4) | CTL | ATL | Form (TSB) |",
          "| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |"]

    for month, entry in monthly.items():
        if entry.get("hrv_mean") is not None:
            hrv = f"{entry['hrv_mean']:.0f} ({entry['hrv_min']:.0f}–{entry['hrv_max']:.0f})"
        else:
            hrv = "-"
        rhr = f"{entry['resting_hr_mean']:.0f}" if entry.get("resting_hr_mean") is not None else "-"
        sleep = f"{entry['sleep_hours_mean']:.1f} h" if entry.get("sleep_hours_mean") is not None else "-"
        score = f"{entry['sleep_score_mean']:.0f}" if entry.get("sleep_score_mean") is not None else "-"
        # Stress ist die Befinden-Skala 1–4 (1 = kaum): ohne Nachkommastelle würden 1,4 und 2,4 zu 1 und 2.
        stress = f"{entry['stress_mean']:.1f}" if entry.get("stress_mean") is not None else "-"
        ctl = entry.get("ctl_fitness")
        atl = entry.get("atl_fatigue")
        tsb = entry.get("form_tsb")
        md.append(f"| {month} | {entry['days']} | {hrv} | {rhr} | {sleep} | {score} | {stress} "
                  f"| {ctl if ctl is not None else '-'} | {atl if atl is not None else '-'} "
                  f"| {tsb if tsb is not None else '-'} |")

    phases = hrv_trend_phases(wellness_map)
    if phases:
        md.append(f"\n### 📉 Phasen mit gesenkter HRV ({len(phases)})\n")
        md.append("*7-Tage-Mittel von ln rMSSD unter der eigenen Baseline − 1 SD (30 Tage "
                  "davor), nach Plews et al. 2012. Werte in ms zurückgerechnet. "
                  "Aussagekräftiger als Einzeltage.*\n")
        md.append("| Von | Bis | Tage | Tiefster 7-Tage-Wert | Baseline | Abweichung |")
        md.append("| :--- | :--- | :--- | :--- | :--- | :--- |")
        for ph in phases:
            md.append(f"| {ph['from']} | {ph['to']} | {ph['days']} | {ph['lowest_ms']} ms "
                      f"| {ph['baseline_ms']} ms | {ph['deviation_pct']:+.1f}% |")

    anomalies = detect_wellness_anomalies(wellness_map)
    if anomalies:
        total = count_wellness_anomalies(wellness_map)
        shown = (f"{total} Tage" if total == len(anomalies)
                 else f"{total} Tage, hier die {len(anomalies)} deutlichsten")
        md.append(f"\n### ⚠️ Einzeltag-Ausreisser der HRV ({shown})\n")
        md.append("*HRV eines Tages mehr als eine Standardabweichung unter der Baseline der 30 "
                  "Kalendertage davor. Bauartbedingt trifft das etwa jeden sechsten Tag; "
                  "Einzeltage nur zusammen mit den Phasen oben deuten.*\n")
        md.append("| Datum | HRV | Baseline | Abweichung | Ruhe-HF | Schlaf | Notiz |")
        md.append("| :--- | :--- | :--- | :--- | :--- | :--- | :--- |")
        for entry in anomalies:
            sleep = f"{entry['sleep_hours']} h" if entry.get("sleep_hours") else "-"
            note = str(entry.get("comments") or "-").replace("|", "-")
            md.append(f"| {entry['date']} | {entry['hrv']} | {entry['baseline']} "
                      f"| {entry['deviation_pct']}% | {entry.get('resting_hr') or '-'} | {sleep} | {note} |")

    return md


def build_quick_markdown(activities_list: list, profile: dict, wellness_map: dict = None,
                         history_activities: list = None, reference_days: int = 90) -> str:
    """Hochdetailliertes Markdown-Dossier einzelner Einheiten für KI-Analysen.

    Enthält Profil, Erholungskontext, physiologische Kennzahlen, Zonen- und
    Intervalltabellen, Pacing-Phasen, Bestwerte-Kurven und Verlaufsprofil.

    `history_activities` (üblicherweise der Historien-Cache) dient als Bezugsgrösse:
    Ohne sie ist „NP 248 W" für eine KI nicht bewertbar — erst der Vergleich mit den
    letzten `reference_days` Tagen macht daraus eine Aussage. Fehlt der Cache,
    entfällt der Einordnungs-Block ersatzlos.
    """
    from datetime import datetime
    sorted_activities = sorted(activities_list, key=lambda x: x.get("date", ""), reverse=True)
    md = []

    # 1. Header & Generierungs-Info
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    md.append("# ⚡ Intervals.icu Quick-Export (Detailanalyse für KI & NotebookLM)")
    md.append(f"*Generiert am: {now_str} | Analysierte Einheiten: {len(sorted_activities)}*\n")
    md.extend(_quick_reading_guide(bool(history_activities), reference_days))
    md.append("---\n")

    # 2. Athleten-Profil & Schwellen
    md.append("## 👤 Athleten-Profil & physiologische Schwellen (tagesaktuell)")
    md.extend(_md_athlete_profile(profile))
    md.append("\n---\n")
    cyc = profile.get("cycling", {}) if isinstance(profile, dict) else {}
    run = profile.get("running", {}) if isinstance(profile, dict) else {}

    # 3. Vergleichende Übersicht (nur wenn mehrere Einheiten exportiert werden)
    if len(sorted_activities) > 1:
        md.extend(_md_multi_activity_summary(sorted_activities))

    # 4. Erholungs- & Form-Kontext (Tagesverlauf)
    #
    # Das Wellness-Fenster reicht bewusst weit zurück, damit sich Baselines rechnen
    # lassen. Als Tabelle erscheinen aber nur die Tage rund um die exportierten
    # Einheiten — 42 Tageszeilen wären hier reine Token-Last.
    if wellness_map:
        md.extend(_md_wellness_context(wellness_map, sorted_activities))

    # 4. Detaillierte Einheiten-Analysen
    for idx, act in enumerate(sorted_activities, 1):
        md.extend(_md_activity_block(act, idx, profile, wellness_map,
                                     history_activities, reference_days))

    return "\n".join(md) + "\n"


def _md_hrv_rows(sm: dict) -> list:
    """Tabellenzeilen für DFA α1, HRVT1-Schätzung und Atemfrequenz; leer ohne diese Streams."""
    rows = []
    valid = sm.get("dfa_a1_valid_sec")
    if sm.get("dfa_a1_avg") is not None and valid:
        dfa_cell = f"{fmt_number(sm.get('dfa_a1_avg'), '.2f')} ({format_duration(valid)} gültig)"
        zone_cell = (f"{format_duration(sm.get('dfa_a1_above_hrvt1_sec'))} / "
                     f"{format_duration(sm.get('dfa_a1_below_hrvt2_sec'))}")
        rows.append(f"| **DFA α1 Ø (Messzeit)** | {dfa_cell} | **Zeit α1 > 0,75 / < 0,5** | {zone_cell} |")
    parts = []
    if sm.get("hrvt1_hr") is not None:
        parts.append(f"{sm['hrvt1_hr']} bpm")
    if sm.get("hrvt1_power") is not None:
        parts.append(f"{sm['hrvt1_power']} W")
    resp = sm.get("respiration_avg")
    if parts or resp is not None:
        thr_cell = " / ".join(parts) if parts else "-"
        resp_cell = (f"{fmt_number(resp, '.1f')} / {fmt_number(sm.get('respiration_max'), '.1f')} pro min"
                     if resp is not None else "-")
        rows.append(f"| **HRVT1-Schätzung (α1 = 0,75)** | {thr_cell} | **Atemfrequenz Ø / Max** | {resp_cell} |")
    return rows


def _md_activity_block(act: dict, idx: int, profile: dict, wellness_map: dict = None,
                       history_activities: list = None, reference_days: int = 90,
                       title_style: str = "quick") -> list:
    """Markdown-Block einer einzelnen Einheit (Quick-Export, Detailarchiv, Spezialexport).

    `title_style="detail"` setzt das Datum an den Anfang der Überschrift, damit
    Einheiten in langen Archiven über das Datum auffindbar sind.
    """
    md = []
    profile = profile if isinstance(profile, dict) else {}
    cyc = profile.get("cycling", {}) or {}
    run = profile.get("running", {}) or {}
    act_id = act.get("id", "-")
    date_str = str(act.get("date", ""))[:19].replace("T", " ")
    name = act.get("name", "Unbenannt")
    sport = act.get("sport", "cycling")
    sport_icon = "🏃 Laufsport" if sport == "running" else "🚴 Radsport"
    sm = act.get("session_metrics", {})
    deep = act.get("deep_analysis") or {}
    
    mode_str = "Indoor / Smart Trainer" if sm.get("trainer") is True else "Outdoor"

    if title_style == "detail":
        md.append(f"## {str(act.get('date', ''))[:10]} · {sport_icon} · {name}")
    else:
        md.append(f"## {sport_icon} Einheit {idx}: {name} ({date_str})")
    md.append(f"*ID: `{act_id}` | Typ: {act.get('type', 'Ride')} | Modus: {mode_str} | Quelle: intervals.icu*\n")
    if act.get(DEEP_MISSING_FLAG):
        md.append("> ⚠ Tiefenanalyse unvollständig: Die Sekundendaten waren beim Abruf nicht "
                  "erreichbar. Der nächste Export holt sie nach.\n")
    elif title_style == "detail" and not has_full_depth(act):
        md.append("> Nur Kennzahlen, Zonen und Intervalle: Für diese Einheit liegt noch keine "
                  "Sekundenauswertung vor (Phasen, Efforts, Verlauf).\n")

    # A. Kontext, Notizen & subjektives Feedback
    desc = act.get("description")
    feel = sm.get("feel")
    rpe = sm.get("perceived_exertion")
    ctx = act.get("context_factors")

    has_context_block = desc or feel is not None or rpe is not None or ctx
    if has_context_block:
        md.append("### 📋 Kontext, Feedback & Besonderheiten")
        if desc:
            md.append(f"- **Beschreibung / Notiz**: {desc}")
        if feel is not None or rpe is not None:
            feel_str = f"{feel}/5" if feel is not None else "-"
            rpe_str = f"{rpe}/10 (RPE)" if rpe is not None else "-"
            md.append(f"- **Subjektives Empfinden**: Gefühl: {feel_str} | Belastung: {rpe_str}")
        if ctx:
            tags = ", ".join(ctx.get("tags", [])) if ctx.get("tags") else "Keine"
            ctx_note = f" (Notiz: {ctx.get('note')})" if ctx.get("note") else ""
            md.append(f"- **HRV-Kontextfaktoren**: {tags}{ctx_note}")
        md.append("")

    # A2. Erholungszustand am Trainingstag, relativ zur eigenen Baseline
    md.extend(_md_recovery_state(act, wellness_map))
    md.extend(_md_form_before(act, wellness_map))

    # B. Physiologische Kennzahlen-Tabelle
    md.append("### 📊 Physiologische Kennzahlen & Belastungsmetriken")
    dur_s = sm.get("duration_sec") or 0
    dur_str = f"{format_duration(dur_s)} ({dur_s} s)"
    dist_m = sm.get("distance_m")
    dist_str = f"{dist_m/1000.0:.2f} km" if dist_m else "-"
    
    eg = sm.get("elevation_gain_m")
    el = sm.get("elevation_loss_m")
    elev_str = f"+{int(eg)} m / -{int(el)} m" if (eg is not None and el is not None) else (f"+{int(eg)} m" if eg is not None else "-")

    cal = sm.get("calories")
    carbs = sm.get("carbs_used_g")
    cal_str = f"{cal} kcal / {carbs} g Carbs" if (cal and carbs) else (f"{cal} kcal" if cal else "-")
    # Mechanische Arbeit (kJ) vorneweg: gemessen, sonst aus Ø Leistung × Zeit genähert (≈)
    work = _fmt_work(sm)
    energy_label = "Arbeit / Energie / Carbs" if work else "Energie / Carbs"
    if work:
        cal_str = f"{work} · {cal_str}" if cal_str != "-" else work

    avg_hr = sm.get("avg_hr") or "-"
    max_hr = sm.get("max_hr") or "-"
    hrr = sm.get("heart_rate_recovery")
    hrr_str = f"{hrr} bpm (1 min)" if hrr else "-"
    
    tss_raw = sm.get("training_stress_score")
    tss = tss_raw if tss_raw is not None else "-"
    raw_if = sm.get("intensity_factor")
    if_str = fmt_number(raw_if, ".2f")
    vi = sm.get("variability_index")
    vi_str = fmt_number(vi, ".2f")
    ef = sm.get("efficiency_factor")
    ef_str = fmt_number(ef, ".2f")
    dec = sm.get("aerobic_decoupling")
    dec_str = fmt_number(dec, ".1f", "%")
    if dec_str != "-" and abs(dec) > DECOUPLING_PLAUSIBLE_RANGE:
        # Gleiche Grenze wie in der Historie: so ein Wert ist ein Messartefakt
        # (sehr niedrige Intensität, Pausen), keine physiologische Drift.
        dec_str += " (unplausibel, Messartefakt)"
    j_ftp = sm.get("joules_above_ftp")
    j_str = f"{j_ftp/1000.0:.1f} kJ" if j_ftp else "-"

    md.append("| Metrik | Wert | Metrik | Wert |")
    md.append("| :--- | :--- | :--- | :--- |")
    md.append(f"| **Dauer (in Bewegung)** | {dur_str} | **Distanz** | {dist_str} |")
    md.append(f"| **Höhenmeter (+ / -)** | {elev_str} | **{energy_label}** | {cal_str} |")
    
    if sport == "running":
        p_sec = sm.get("avg_pace_sec_per_km")
        pace_str = f"{p_sec//60}:{p_sec%60:02d}/km" if p_sec else "-"
        gap_sec = sm.get("gap_pace_sec_per_km")
        gap_str = f"{gap_sec//60}:{gap_sec%60:02d}/km" if gap_sec else "-"
        spm = sm.get("avg_cadence_spm") or "-"
        stride = f"{sm.get('avg_stride_m'):.2f} m" if sm.get("avg_stride_m") else "-"
        
        md.append(f"| **Ø Pace** | {pace_str} | **GAP Pace (Steigungsbereinigt)** | {gap_str} |")
        md.append(f"| **Schrittfrequenz (SPM)** | {spm} spm | **Schrittlänge** | {stride} |")
        if sm.get("avg_power"):
            md.append(f"| **Lauf-Leistung (Stryd Ø/NP)** | {sm.get('avg_power')} W / {sm.get('norm_power', '-')} W | **Training Stress (TSS / IF)** | {tss} / {if_str} |")
        else:
            md.append(f"| **Training Stress (TSS / IF)** | {tss} / {if_str} | **Effizienzfaktor (EF)** | {ef_str} |")
    else:
        avg_w = sm.get("avg_power") or "-"
        np_w = sm.get("norm_power") or "-"
        cad = sm.get("avg_cadence") or "-"
        trq = f"{sm.get('avg_torque'):.1f} Nm" if sm.get("avg_torque") else "-"
        if trq == "-":
            # Intervals.icu liefert kein Ø-Drehmoment; beim Schreiben genähert, damit auch
            # bereits gespeicherte Einheiten es zeigen.
            est = derived_torque(sm.get("avg_power"), sm.get("avg_cadence"))
            if est:
                trq = f"{est:.1f} Nm (aus Ø Leistung/TF berechnet)"
        
        md.append(f"| **Ø Leistung (Avg Power)** | {avg_w} W | **Gewichtete Leistung (NP)** | {np_w} W |")
        md.append(f"| **Intensitätsfaktor (IF)** | {if_str} | **Training Stress Score (TSS)** | {tss} |")
        md.append(f"| **Variabilitätsindex (VI)** | {vi_str} | **Effizienzfaktor (EF)** | {ef_str} |")
        md.append(f"| **Ø Trittfrequenz / Drehmoment** | {cad} rpm / {trq} | **Joules > FTP** | {j_str} |")
        
    md.append(f"| **Ø Herzfrequenz / Max HF** | {avg_hr} bpm / {max_hr} bpm | **Herzerholung (HRR)** | {hrr_str} |")
    md.append(f"| **Aerobe Entkopplung (Pw:HR)** | {dec_str} | **W'bal Entleerung** | {sm.get('max_wbal_depletion', '-')} J |")
    md.extend(_md_hrv_rows(sm))

    # Bezugswerte am Trainingstag: FTP (drinnen/draussen) und Tagesgewicht.
    act_ftp = activity_ftp(act, profile)
    act_weight = activity_weight(act, profile, wellness_map)
    env = "Lauf" if sport == "running" else ("drinnen" if _is_indoor(act) else "draussen")
    ftp_cell = f"{act_ftp} W ({env})" if act_ftp else "-"
    if sm.get("eftp_w"):
        ftp_cell += f" · eFTP {sm['eftp_w']} W"
    ref_power = sm.get("norm_power") or sm.get("avg_power")
    if act_weight:
        wkg = f" · {'NP' if sm.get('norm_power') else 'Ø'} {ref_power / act_weight:.2f} W/kg" \
            if ref_power else ""
        weight_cell = f"{act_weight:.1f} kg{wkg}"
    else:
        weight_cell = "-"
    md.append(f"| **FTP am Trainingstag** | {ftp_cell} | **Tagesgewicht** | {weight_cell} |")

    # Diese drei Kennzahlen wurden bislang extrahiert, aber nie ausgegeben.
    peak_w = sm.get("max_power")
    peak_str = f"{peak_w} W" if peak_w else "-"
    pol = sm.get("polarization_index")
    pol_str = f"{pol:.2f}" if pol is not None else "-"
    elapsed = sm.get("elapsed_time_sec")
    if elapsed and dur_s and elapsed > dur_s:
        standstill = elapsed - dur_s
        stand_str = f"{format_duration(standstill)} ({standstill / elapsed * 100:.0f}% der Gesamtzeit)"
    else:
        stand_str = "-"
    md.append(f"| **Spitzenleistung (Peak)** | {peak_str} | **Polarisierungsindex** | {pol_str} |")
    md.append(f"| **Gesamtzeit inkl. Pausen** | {format_duration(elapsed) if elapsed else '-'} | **Standzeit** | {stand_str} |")

    # Coasting / Freilauf-Statistik (für Radsport)
    coasting = deep.get("coasting_stats")
    if coasting:
        ped_m = format_duration(coasting.get("pedaling_sec"))
        cst_m = format_duration(coasting.get("coasting_sec"))
        md.append(f"| **Tretzeit vs. Freilauf (Rollen)** | {ped_m} ({coasting.get('pedaling_pct')}%) / {cst_m} ({coasting.get('coasting_pct')}%) | **Umgebung** | {ENV_LABELS[env]} |")

    md.append("")

    # B2. Einordnung gegen die letzten Wochen
    md.extend(_md_reference_context(
        build_reference_context(act, history_activities, reference_days)))

    # C. Zonen-Verteilungen (Power & HF)
    pw_zones = sm.get("power_zones_sec") or {}
    hr_zones = sm.get("hr_zones_sec") or {}
    pace_zones = sm.get("pace_zones_sec") or {}

    if pw_zones or hr_zones or pace_zones:
        act_bounds = act.get("zone_bounds") or {}
        sport_profile = run if sport == "running" else cyc
        pace_title = f"Pace-Zonen ({act.get('pace_zones_basis', 'Pace')})"
        md.append("### 🎯 Zonen-Verteilung (Verweildauer)")

        for title, zones, bounds_key, unit in (
            ("Leistungs-Zonen (Power Zones)", pw_zones, "power", "W"),
            ("Herzfrequenz-Zonen (HR Zones)", hr_zones, "hr", "bpm"),
            (pace_title, pace_zones, "pace", "s/km"),
        ):
            if not zones:
                continue

            # Grenzen stammen aus der Aktivität (galten zu ihrem Zeitpunkt), die
            # Namen aus dem Profil — nur dort liefert die API sie.
            bounds = apply_zone_names(
                act_bounds.get(bounds_key) or {},
                (sport_profile or {}).get(f"{bounds_key}_zone_names"))
            exclusive = exclusive_zone_times(zones)
            # Anteile beziehen sich auf die Summe der echten Zonen, nicht auf die
            # Bewegungszeit: Beide weichen um Messlücken leicht voneinander ab.
            total = sum(exclusive.values())
            if total <= 0:
                continue

            md.append(f"#### {title}")
            md.append("| Zone | Bereich | Dauer | Anteil (%) |")
            md.append("| :--- | :--- | :--- | :--- |")
            for zid, secs in exclusive.items():
                pct = round((secs / total) * 100.0, 1)
                zone_range = format_zone_range(bounds, zid, unit) or "-"
                md.append(f"| **{zone_label(bounds, zid)}** | {zone_range} "
                          f"| {format_duration(secs)} ({secs}s) | {pct}% |")

            # Sammelbänder getrennt ausweisen, damit klar ist, dass sie überlappen.
            for zid, secs in overlapping_zone_times(zones).items():
                pct = round((secs / total) * 100.0, 1)
                band = "*innerhalb der Zonen oben*"
                if bounds_key == "power" and str(zid).upper() == "SS":
                    band = _sweet_spot_range_text(sport_profile, act_ftp) or band
                md.append(f"| *{zid} (überlappt)* | {band} "
                          f"| {format_duration(secs)} ({secs}s) | {pct}% |")
            md.append("")

    # D. Pacing- & Ermüdungsphasen (Phasentabelle / Quartile)
    pacing_segs = deep.get("pacing_segments") or []
    if pacing_segs:
        md.append("### 📈 Pacing- & Ermüdungsverlauf (Phasenaufteilung)")
        md.append("*Leistung und Herzfrequenz in vier gleich langen Abschnitten. Die letzte "
                  "Spalte vergleicht die Effizienz (NP/HF) jeder Phase mit Phase 1 "
                  "(positiv = Effizienz gesunken). Das ist nicht die Entkopplung von "
                  "Intervals.icu (Kennzahlentabelle oben), die die Anfangsphase anders "
                  "behandelt; Phase 1 enthält das Einfahren. Erst ab 20 min ausgewiesen.*")
        md.append("| Phase | Start | Dauer | Ø Leistung | NP | Ø HF | Ø TF | Effizienz (NP/HF) | EF-Änderung ggü. Phase 1 |")
        md.append("| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |")
        for ps in pacing_segs:
            p_start = format_time_offset(ps.get("start_offset_sec"))
            p_dur = format_duration(ps.get("duration_sec"))
            p_w = f"{ps.get('avg_power')} W" if ps.get("avg_power") else "-"
            p_np = f"{ps.get('norm_power')} W" if ps.get("norm_power") else "-"
            p_hr = f"{ps.get('avg_hr')} bpm" if ps.get("avg_hr") else "-"
            p_cad = f"{ps.get('avg_cadence')} rpm" if ps.get("avg_cadence") else "-"
            p_ef = fmt_number(ps.get("efficiency_factor"), ".2f")
            p_dec_val = ps.get("decoupling_pct")
            if (dur_s or 0) < PHASE_EF_MIN_DURATION_SEC:
                p_dec = "-"
            elif p_dec_val is None:
                p_dec = "Basis"
            else:
                p_dec = fmt_number(p_dec_val, "+.1f", "%")
            md.append(f"| **{ps.get('phase')}** | {p_start} | {p_dur} | {p_w} | {p_np} | {p_hr} | {p_cad} | {p_ef} | {p_dec} |")
        md.append("")

    # E. Intervall- / Runden-Aufschlüsselung (falls vorhanden)
    intervals = act.get("intervals") or []
    if intervals and len(intervals) > 0:
        # DFA α1 / Atemfrequenz als Zusatzspalten nur, wenn die Aufzeichnung sie enthält.
        has_dfa = any(iv.get("avg_dfa_a1") is not None for iv in intervals)
        has_resp = any(iv.get("avg_respiration") is not None for iv in intervals)
        extra_head = (" Ø α1 |" if has_dfa else "") + (" Ø AF |" if has_resp else "")
        extra_sep = (" :--- |" if has_dfa else "") + (" :--- |" if has_resp else "")
        md.append(f"### ⚡ Detaillierte Intervall- & Lap-Tabelle ({len(intervals)} Abschnitte)")
        md.append("| # | Start | Typ / Label | Dauer | Ø Watt / Pace | NP / GAP | %FTP / Schwelle | Ø HF | Max HF | Ø TF | Decoupling |" + extra_head)
        md.append("| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |" + extra_sep)
        for iv in intervals:
            iv_num = iv.get("interval_number", "-")
            iv_start = format_time_offset(iv.get("start_offset_sec"))
            lbl = iv.get("label", "-").replace("|", "-")
            dur_iv = format_time_offset(iv.get("duration_sec"))
            
            if sport == "running":
                iv_p = iv.get("avg_pace_sec_per_km")
                iv_p_str = f"{iv_p//60}:{iv_p%60:02d}/km" if iv_p else "-"
                iv_gap = iv.get("gap_pace_sec_per_km")
                iv_gap_str = f"{iv_gap//60}:{iv_gap%60:02d}/km" if iv_gap else "-"
                metric1 = iv_p_str
                metric2 = iv_gap_str
            else:
                w = iv.get("avg_power")
                metric1 = f"{w} W" if w else "-"
                np_iv = iv.get("norm_power")
                metric2 = f"{np_iv} W" if np_iv else "-"

            int_str = fmt_number(iv.get("intensity_pct"), ".1f", "%")
            h_avg = str(iv.get("avg_hr") or "-")
            h_max = str(iv.get("max_hr") or "-")
            cad_iv = str(iv.get("avg_cadence") or "-")
            dec_iv = fmt_number(iv.get("decoupling"), ".1f", "%")
            
            bold = "**" if iv.get("is_work_interval") else ""
            extra = (f" {fmt_number(iv.get('avg_dfa_a1'), '.2f')} |" if has_dfa else "") + \
                (f" {fmt_number(iv.get('avg_respiration'), '.1f')} |" if has_resp else "")
            md.append(f"| {bold}{iv_num}{bold} | {iv_start} | {bold}{lbl}{bold} | {dur_iv} | {bold}{metric1}{bold} | {metric2} | {int_str} | {h_avg} | {h_max} | {cad_iv} | {dec_iv} |" + extra)
        if has_dfa or has_resp:
            md.append("")
            md.append("*Ø α1 = DFA α1 (über 0,75 aerob, unter 0,5 oberhalb der zweiten Schwelle); "
                      "Ø AF = Atemfrequenz in Atemzügen pro Minute.*")
        md.append("")

    # F. Tiefenanalyse (Power-Kurve, Belastungsspitzen, Histogramm)
    power_curve = deep.get("power_curve")
    pace_curve = deep.get("pace_curve")
    efforts = deep.get("detected_efforts") or []
    hist_p = deep.get("power_distribution")
    hist_s = deep.get("pace_distribution")

    has_deep_block = power_curve or pace_curve or efforts or hist_p or hist_s
    if has_deep_block:
        md.append("### 🔬 Stream-Tiefenanalyse & Belastungsdynamik")

        # 1. Bestwerte-Kurve
        if power_curve:
            md.append("#### Mean Maximal Power (Bestwerte-Kurve)")
            headers = list(power_curve.keys())
            md.append("| Dauer | " + " | ".join(headers) + " |")
            md.append("| :--- | " + " | ".join([":---"] * len(headers)) + " |")
            
            row_w = [f"{power_curve[k]} W" for k in headers]
            md.append("| **Max Power** | " + " | ".join(row_w) + " |")
            if act_weight and act_weight > 0:
                row_wkg = [f"{power_curve[k] / act_weight:.2f}" for k in headers]
                md.append(f"| **Relativ (W/kg bei {act_weight:.1f} kg)** | " + " | ".join(row_wkg) + " |")
            md.append("")

        elif pace_curve:
            md.append("#### Bestzeiten-Pace-Kurve")
            headers = list(pace_curve.keys())
            md.append("| Dauer | " + " | ".join(headers) + " |")
            md.append("| :--- | " + " | ".join([":---"] * len(headers)) + " |")
            row_p = [f"{pace_curve[k]//60}:{pace_curve[k]%60:02d}/km" for k in headers]
            md.append("| **Beste Pace** | " + " | ".join(row_p) + " |")
            md.append("")

        # 2. Erkannte Belastungsspitzen (Detected Efforts)
        if efforts:
            md.append(f"#### Automatisch identifizierte Belastungsspitzen ({len(efforts)} Efforts)")
            md.append("*Erkennung heuristisch: Rad ab 88 % FTP, Lauf ab 90 % der "
                      "Schwellengeschwindigkeit, mindestens 20 s, Lücken bis 5 s überbrückt. "
                      "Die Art folgt den eigenen Zonen (Sweetspot = SS-Band).*")
            md.append("| # | Art | Start | Dauer | Ø Leistung / Pace | Max Leistung / Best Pace | W/kg / Intensität | Ø HF | Max HF | Ø TF |")
            md.append("| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |")
            sport_ftp = act_ftp
            for e_idx, eff in enumerate(efforts, 1):
                e_start = format_time_offset(eff.get("start_offset_sec"))
                e_dur = format_time_offset(eff.get("duration_sec"))
                
                if "avg_pace_sec_per_km" in eff:
                    p_a = eff.get("avg_pace_sec_per_km")
                    e_metric1 = f"{p_a//60}:{p_a%60:02d}/km" if p_a else "-"
                    p_b = eff.get("best_pace_sec_per_km")
                    e_metric2 = f"{p_b//60}:{p_b%60:02d}/km" if p_b else "-"
                    e_rel = f"{eff.get('intensity_pct'):.1f}%" if eff.get("intensity_pct") else "-"
                else:
                    w_a = eff.get("avg_power")
                    e_metric1 = f"{w_a} W" if w_a else "-"
                    w_m = eff.get("max_power")
                    e_metric2 = f"{w_m} W" if w_m else "-"
                    w_kg_eff = f"{w_a / act_weight:.2f} W/kg" if (w_a and act_weight) else "-"
                    e_rel = w_kg_eff

                e_hr = str(eff.get("avg_hr") or "-")
                e_mhr = str(eff.get("max_hr") or "-")
                e_cad = str(eff.get("avg_cadence") or "-")
                e_kind = classify_effort(
                    eff, ftp=sport_ftp,
                    threshold_speed=run.get("threshold_speed") if sport == "running" else None,
                    zones=run if sport == "running" else cyc)
                md.append(f"| {e_idx} | {e_kind} | {e_start} | {e_dur} | **{e_metric1}** | {e_metric2} | {e_rel} | {e_hr} | {e_mhr} | {e_cad} |")
            md.append("")

        # 3. Belastungs-Histogramm
        if hist_p:
            md.append("#### Belastungsverteilung (Watt-Histogramm)")
            md.append("| Leistungsband | Dauer | Anteil (%) |")
            md.append("| :--- | :--- | :--- |")
            tot_hist = sum(hist_p.values())
            for band_name, secs in hist_p.items():
                pct = round((secs / tot_hist) * 100.0, 1) if tot_hist > 0 else 0
                md.append(f"| **{band_name} W** | {format_duration(secs)} ({secs}s) | {pct}% |")
            md.append("")
            
        elif hist_s:
            md.append("#### Pace-Verteilung (Pace-Histogramm)")
            md.append("| Pace-Band (sek/km) | Dauer | Anteil (%) |")
            md.append("| :--- | :--- | :--- |")
            tot_hist = sum(hist_s.values())
            for band_name, secs in hist_s.items():
                pct = round((secs / tot_hist) * 100.0, 1) if tot_hist > 0 else 0
                md.append(f"| **{band_name} s/km** | {format_duration(secs)} ({secs}s) | {pct}% |")
            md.append("")

    # G. Verlaufsprofil
    md.extend(_md_series_profile(deep))

    md.append("\n---\n")

    return md


def build_detail_markdown(activities_list: list, profile: dict, wellness_map: dict = None,
                          history_activities: list = None, reference_days: int = 90,
                          title: str = "Detailarchiv", scope_note: str = "") -> str:
    """Einzeleinheiten eines längeren Zeitraums in voller Tiefe (eigene Datei).

    Ergänzt die Historie, die nur Monatswerte und eine Zeile je Einheit enthält:
    Hier steht jede Einheit mit denselben Blöcken wie im Quick-Export, damit eine KI
    einzelne Trainings über Wochen hinweg vergleichen kann. Genutzt für das
    Detailarchiv (letzte N Wochen) und den Spezialexport (frei gewählter Zeitraum).
    """
    from datetime import datetime
    acts = sorted((a for a in (activities_list or []) if isinstance(a, dict)),
                  key=lambda x: str(x.get("date", "")), reverse=True)
    dates = [str(a.get("date", ""))[:10] for a in acts if a.get("date")]
    span = f"{min(dates)} bis {max(dates)}" if dates else "–"

    md = [f"# 📚 Intervals.icu {title} (Einzeleinheiten für KI & Gemini Notebook)",
          f"*Generiert am: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} | "
          f"Zeitraum: {span} | Einheiten: {len(acts)}*"]
    if scope_note:
        md.append(f"*{scope_note}*")
    md.append("")
    md.extend(_detail_reading_guide(reference_days))
    md.extend(_quick_reading_guide(bool(history_activities), reference_days))
    md.append("---\n")

    md.append("## 👤 Athleten-Profil & physiologische Schwellen (tagesaktuell)")
    md.extend(_md_athlete_profile(profile))
    md.append("\n---\n")

    if not acts:
        md.append("*Im gewählten Zeitraum liegen keine Einheiten vor.*")
        return "\n".join(md) + "\n"

    md.extend(_md_multi_activity_summary(acts))
    for idx, act in enumerate(acts, 1):
        md.extend(_md_activity_block(act, idx, profile, wellness_map, history_activities,
                                     reference_days, title_style="detail"))
    return "\n".join(md) + "\n"


def _detail_reading_guide(reference_days: int) -> list:
    return [
        "## 🗂 Aufbau dieser Datei\n",
        "- Jede Einheit steht einzeln, mit denselben Blöcken wie im Quick-Export. Ihre "
        "Überschrift beginnt mit dem Datum (JJJJ-MM-TT), damit sich Einheiten gezielt "
        "finden und vergleichen lassen, etwa „Vergleiche die Einheit vom 2026-12-10 mit "
        "der vom 2026-11-12“.",
        "- Für Trends über Monate ist die Historie (`gemini_training_history.md`) die "
        "bessere Quelle; diese Datei liefert die Einzelheiten.",
        "- Das Profil oben ist tagesaktuell. FTP und Gewicht, die für eine Einheit "
        "galten, stehen in ihrer Kennzahlentabelle (Stand am Trainingstag).",
        f"- Die Einordnung jeder Einheit vergleicht mit den {reference_days} Tagen davor.",
    ]


def _md_multi_activity_summary(activities: list) -> list:
    """Kompakte Vergleichstabelle, wenn mehrere Einheiten auf einmal exportiert werden."""
    if len(activities) <= 1:
        return []

    lines = [
        "## 📋 Vergleichende Übersicht der exportierten Einheiten\n",
        "| Datum | Einheit | Sport | Dauer | Distanz | Ø / NP / Pace | Ø / Max HF | Ø TF / Drehmoment "
        "| Arbeit / KH | TSS | IF | EF | Drift |",
        "| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
    ]
    for act in activities:
        d = str(act.get("date", ""))[:10]
        nm = act.get("name", "Unbenannt").replace("|", "-")
        sp = "🏃 Lauf" if act.get("sport") == "running" else "🚴 Rad"
        sm = act.get("session_metrics", {})
        dur = format_duration(sm.get("duration_sec"))
        dist_m = sm.get("distance_m")
        dist = f"{dist_m/1000.0:.1f} km" if dist_m else "-"

        if act.get("sport") == "running":
            p = sm.get("avg_pace_sec_per_km")
            p_str = f"{p//60}:{p%60:02d}/km" if p else "-"
            gap = sm.get("gap_pace_sec_per_km")
            gap_str = f"GAP {gap//60}:{gap%60:02d}/km" if gap else ""
            perf = f"{p_str} ({gap_str})" if gap_str else p_str
        else:
            w = sm.get("avg_power")
            w_str = f"{w} W" if w else "-"
            np_w = sm.get("norm_power")
            np_str = f"NP {np_w} W" if np_w else ""
            perf = f"{w_str} ({np_str})" if np_str else w_str

        tss_raw = sm.get("training_stress_score")
        tss = str(tss_raw) if tss_raw is not None else "-"
        raw_if = sm.get("intensity_factor")
        if_str = f"{raw_if:.2f}" if raw_if is not None else "-"
        ef = sm.get("efficiency_factor")
        ef_str = f"{ef:.2f}" if ef is not None else "-"
        dec = sm.get("aerobic_decoupling")
        dec_str = f"{dec:+.1f}%" if dec is not None else "-"

        lines.append(f"| {d} | **{nm}** | {sp} | {dur} | {dist} | {perf} | {_fmt_hr_pair(sm)} "
                     f"| {_fmt_cadence_torque(sm, act.get('sport'))} | {_fmt_work_carbs(sm)} "
                     f"| {tss} | {if_str} | {ef_str} | {dec_str} |")

    lines.append("\n---\n")
    return lines


def _md_wellness_context(wellness_map: dict, sorted_activities: list) -> list:
    """Tabelle „Erholungs- & Form-Kontext“ für die Tage rund um die exportierten Einheiten.

    Befinden steht nur in Spalten, die im Fenster mindestens einen Wert haben; leere Tage
    zeigen „-“. Die Skala steht einmal unter der Tabelle, nur wenn Befinden vorkommt.
    """
    sorted_wellness = _wellness_window(wellness_map, sorted_activities)
    fields = [f for f in BEFINDEN_FIELDS if any(w.get(f[0]) is not None for _d, w in sorted_wellness)]
    head = (["Datum", "Gewicht", "Schlaf", "HRV", "Ruhe-HF", "SpO2", "CTL (Fitness)", "ATL (Ermüdung)",
             "Form (TSB)"] + [label for _key, label, _words in fields] + ["Notiz"])
    md = [f"## 🛌 Erholungs- & Form-Kontext ({len(sorted_wellness)} Tage)",
          "| " + " | ".join(head) + " |",
          "|" + " :--- |" * len(head)]

    for d, w in sorted_wellness:
        sl_val = w.get('sleep_hours')
        score = w.get('sleep_score')
        if sl_val is not None:
            sl = f"{sl_val}h (Score {score})" if score is not None else f"{sl_val}h"
        else:
            sl = "-"
        spo2 = f"{w.get('spO2')}%" if w.get('spO2') is not None else "-"
        cells = [d, _fmt_day_weight(w), sl, str(w.get('hrv', '-')), str(w.get('resting_hr', '-')), spo2,
                 str(w.get('ctl_fitness', '-')), str(w.get('atl_fatigue', '-')), str(w.get('form_tsb', '-'))]
        cells += [befinden_text(key, w.get(key)) if w.get(key) is not None else "-" for key, _l, _w in fields]
        note_parts = []
        if w.get("readiness") is not None:
            note_parts.append(f"Readiness: {w.get('readiness')}")
        if w.get("comments"):
            note_parts.append(str(w.get('comments')))
        cells.append("; ".join(note_parts) if note_parts else "-")
        md.append("| " + " | ".join(cells) + " |")

    if fields:
        md.append("")
        md.append("Befinden = Selbsteinschätzung 1–4, 1 = bestens: "
                  + "; ".join(f"{label} {'/'.join(words)}" for _key, label, words in fields))
    md.append("\n---\n")
    return md


def _wellness_window(wellness_map: dict, activities: list, days_around: int = 7) -> list:
    """Wellness-Tage rund um die exportierten Einheiten, chronologisch sortiert."""
    dates = [str(a.get("date", ""))[:10] for a in activities if a.get("date")]
    if not dates:
        return sorted(wellness_map.items())

    from datetime import datetime, timedelta
    try:
        oldest = (datetime.strptime(min(dates), "%Y-%m-%d")
                  - timedelta(days=days_around)).strftime("%Y-%m-%d")
    except ValueError:
        return sorted(wellness_map.items())

    newest = max(dates)
    return sorted((d, w) for d, w in wellness_map.items() if oldest <= str(d)[:10] <= newest)


def _quick_reading_guide(has_reference: bool, reference_days: int) -> list:
    guide = [
        "\n## 🧭 Lesehilfe für die Analyse\n",
        "- **NP / IF / TSS**: gewichtete Leistung, Intensität relativ zur Schwelle, "
        "Belastungsumfang der Einheit.",
        "- **Effizienzfaktor (EF = NP/HF)**: Leistung je Herzschlag — höher ist besser.",
        "- **Entkopplung**: Auseinanderdriften von Leistung und Herzfrequenz im Verlauf. "
        "Bei **gleichmässig gefahrenen** Einheiten gilt unter ~5 % als gute aerobe "
        "Haltbarkeit; höhere Werte deuten dort auf Ermüdung, Hitze oder zu hohes "
        "Anfangstempo. Bei stark wechselnder Leistung — Gruppenausfahrt mit "
        "Führungsarbeit, Rennen, Intervalle — ist ein hoher Wert dagegen normal und "
        "beschreibt die Pacing-Struktur. Die Pacing-Phasen weiter unten zeigen, welcher "
        "Fall vorliegt.",
        "- **Pacing-Phasen**: gleiche Zeitabschnitte der Einheit. Fallende Leistung bei "
        "steigender Herzfrequenz zeigt Ermüdung im Verlauf.",
        "- **Verlaufsprofil**: verdichteter Zeitverlauf von Leistung und Herzfrequenz, "
        "um Einbrüche und Drift sichtbar zu machen.",
        "- **Form (TSB = CTL − ATL)**: In den Tageswerten von Intervals.icu ist das "
        "Training des Tages bereits enthalten. „Form vor der Einheit“ nennt deshalb "
        "den Vortag, also den Zustand beim Start.",
        "- **Zeiten draussen**: Phasen, Efforts und Verlauf beruhen auf den "
        "Sekundendaten; Pausen fehlen darin. Bei Fahrten draussen sind das "
        "Bewegungszeiten, nicht Uhrzeiten.",
        "- **Heuristiken**: Effort-Erkennung (ab 88 % FTP bzw. 90 % Schwelle, ab 20 s) "
        "und die Plausibilitätsgrenze der Entkopplung (±50 %) sind Faustregeln der "
        "App, keine Normwerte.",
    ]
    if has_reference:
        guide.append(f"- **Einordnung**: Vergleich mit den letzten {reference_days} Tagen aus dem "
                     "lokalen Verlauf. Rang 1 bedeutet bester Wert im Vergleichszeitraum.")
    else:
        guide.append("- *Hinweis: Es liegt kein lokaler Verlauf zum Vergleich vor — die Werte "
                     "stehen daher ohne Bezugsgrösse. Nach einer Historien-Synchronisierung "
                     "enthält der Export zusätzlich eine Einordnung.*")
    return guide


def form_before(activity: dict, wellness_map: dict) -> dict:
    """CTL/ATL/TSB vom Vortag: die Form, mit der die Einheit begonnen wurde.

    Die Wellness-Werte eines Tages enthalten bei Intervals.icu die Einheiten dieses
    Tages bereits (an den eigenen Daten auf ±0,05 bestätigt). Für „wie frisch war
    ich vorher“ zählt deshalb der Vortag (Konvention von TrainingPeaks).
    """
    from datetime import datetime, timedelta
    if not wellness_map:
        return {}
    try:
        day = datetime.strptime(str(activity.get("date", ""))[:10], "%Y-%m-%d")
    except ValueError:
        return {}
    prev = wellness_map.get((day - timedelta(days=1)).strftime("%Y-%m-%d")) or {}
    if prev.get("form_tsb") is None:
        return {}
    return {"ctl": prev.get("ctl_fitness"), "atl": prev.get("atl_fatigue"),
            "tsb": prev.get("form_tsb")}


def _md_form_before(activity: dict, wellness_map: dict) -> list:
    form = form_before(activity, wellness_map)
    if not form:
        return []
    return [f"- **Form vor der Einheit (Vortag)**: TSB {form['tsb']} "
            f"(CTL {form['ctl']}, ATL {form['atl']})\n"]


def _md_recovery_state(activity: dict, wellness_map: dict) -> list:
    """Erholungszustand am Trainingstag im Verhältnis zur eigenen Baseline.

    Ein HRV-Wert von 71 sagt für sich genommen nichts aus — erst der Abstand zur
    persönlichen Baseline macht daraus „erholt" oder „angeschlagen".
    """
    recovery = activity.get("recovery_context") or {}
    if not recovery:
        return []

    date_key = str(activity.get("date", ""))[:10]
    rows = []

    for field, label, unit, higher_is_better in (
        ("hrv", "HRV", "", True),
        ("resting_hr", "Ruhe-HF", " bpm", False),
        ("sleep_hours", "Schlaf", " h", True),
    ):
        value = recovery.get(field)
        if not isinstance(value, (int, float)):
            continue

        baseline = wellness_baseline(wellness_map, date_key, field)
        if baseline.get("mean"):
            mean = baseline["mean"]
            delta_pct = (value - mean) / mean * 100.0
            spread = baseline.get("stdev") or 0
            if spread and abs(value - mean) > spread:
                # Für alle drei Kennwerte gleich: Richtung plus Wertung. Früher war
                # nur eine hohe Ruhe-HF als ungünstig markiert, niedrige HRV und
                # kurzer Schlaf blieben ohne Wertung.
                higher = value > mean
                favourable = higher == higher_is_better
                verdict = (("auffällig hoch" if higher else "auffällig niedrig")
                           + (" (eher günstig)" if favourable else " (ungünstig)"))
            else:
                verdict = "im Normalbereich"
            rows.append(f"| **{label}** | {value}{unit} | {mean:.1f}{unit} "
                        f"({baseline['days']} Tage) | {delta_pct:+.1f}% | {verdict} |")
        else:
            rows.append(f"| **{label}** | {value}{unit} | – | – | keine Baseline verfügbar |")

    if not rows:
        return []

    return (["### 🛌 Erholungszustand am Trainingstag\n",
             "| Kennwert | Am Tag | Baseline | Abweichung | Einordnung |",
             "| :--- | :--- | :--- | :--- | :--- |"] + rows + [""])


def _md_reference_context(reference: dict) -> list:
    """Stellt die Einheit gegen den vorangegangenen Vergleichszeitraum."""
    if not reference:
        return []

    days, sessions = reference["days"], reference["sessions"]
    lower_is_better = (reference.get("sport") == "running")

    md = [f"### 🎯 Einordnung (Referenz: {days} Tage, {sessions} Einheiten)\n",
          "| Kennzahl | Diese Einheit | Bester Wert im Zeitraum | Einordnung |",
          "| :--- | :--- | :--- | :--- |"]

    fmt = _fmt_pace if lower_is_better else (lambda v: f"{v} W")

    for row in reference.get("curve", []):
        own, best = row.get("own"), row.get("best")
        if own is None:
            continue
        own_str = fmt(own)
        if best is None or own <= 0 or best <= 0:
            md.append(f"| {row['duration']} | {own_str} | – | erster Wert im Zeitraum |")
            continue

        ratio = (best / own * 100.0) if lower_is_better else (own / best * 100.0)
        marker = " 🏆 neuer Bestwert" if (own < best if lower_is_better else own > best) else ""
        md.append(f"| {row['duration']} | {own_str} | {fmt(best)} ({row['best_date']}) "
                  f"| {ratio:.0f} % des Bestwerts{marker} |")

    for key, label, formatter in (
        ("tss", "TSS", lambda v: f"{v:.0f}"),
        ("efficiency_factor", "Effizienz (NP/HF)", lambda v: f"{v:.2f}"),
        ("duration_sec", "Dauer", format_duration),
    ):
        entry = reference.get(key) or {}
        own, mean, rank = entry.get("own"), entry.get("mean"), entry.get("rank")
        if own is None or mean is None:
            continue
        rank_str = f"Rang {rank} von {sessions + 1}" if rank else "–"
        md.append(f"| {label} | {formatter(own)} | Ø {formatter(mean)} | {rank_str} |")

    md.append("")
    return md


def _md_series_profile(deep: dict) -> list:
    """Verdichteter Zeitverlauf von Leistung/Pace und Herzfrequenz.

    Die Zeitreihe wird bereits berechnet, landete bisher aber nur im JSON-Export —
    im Markdown-Dossier fehlte der tatsächliche Verlauf vollständig.
    """
    deep = deep or {}
    # Frisch abgerufen liegt die Zeitreihe vor; im Cache nur das verdichtete Profil.
    series = (deep.get("power_timeseries") or deep.get("pace_timeseries")
              or deep.get(SERIES_PROFILE_KEY))
    condensed = condense_series(series, SERIES_PROFILE_POINTS)
    if len(condensed) < 4:
        return []

    is_pace = any("pace" in p for p in condensed)
    value_label = "Pace" if is_pace else "Leistung"

    md = [f"#### Verlaufsprofil ({len(condensed)} Stützpunkte, {value_label} & Herzfrequenz)\n",
          "| Zeit | Wert | HF | Zeit | Wert | HF |",
          "| :--- | :--- | :--- | :--- | :--- | :--- |"]

    def cell(point):
        if point is None:
            return "| | |"
        time_str = format_time_offset(point.get("t"))
        if is_pace:
            value = _fmt_pace(point.get("pace")) if point.get("pace") else "-"
        else:
            value = f"{point['w']} W" if point.get("w") is not None else "-"
        hr_val = point.get("hr")
        return f"| {time_str} | {value} | {hr_val if hr_val is not None else '-'}"

    # Zwei Spaltenpaare nebeneinander halbiert die Zeilenzahl bei gleichem Inhalt.
    half = (len(condensed) + 1) // 2
    for i in range(half):
        left = condensed[i]
        right = condensed[i + half] if (i + half) < len(condensed) else None
        md.append(f"{cell(left)} {cell(right)} |")

    md.append("")
    return md

