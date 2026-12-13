"""Geplante Workouts aus dem Intervals.icu-Kalender als Markdown für NotebookLM.

Reine, GUI- und netzfreie Logik wie in `intervals_analysis.py`. Den Abruf übernimmt
`intervals_api.IntervalsApiService.fetch_planned_events`, den Ablauf
`export_support.export_training_plan` — beide Apps rufen nur diesen einen Weg auf.

Hintergrund: Trainingspläne (etwa aus TrainerDay) landen als Kalendereinträge der
Kategorie `WORKOUT` in Intervals.icu, strukturiert als `workout_doc` mit Schritten,
Wiederholungen und Zielen. Die KI soll den kommenden Plan gegen den aktuellen Stand
aus Quick-Export und Historie halten können. Dafür braucht sie jeden Schritt mit
Dauer und Ziel — relativ *und* absolut, denn „95 % FTP" ist ohne Bezugswert nicht
mit den gefahrenen Watt vergleichbar.

Unbekannte Zieleinheiten werden unverändert ausgegeben, statt einen Wert zu raten:
lieber eine rohe Angabe als eine falsche.
"""
import math
from datetime import datetime

from intervals_analysis import (
    apply_zone_names, exclusive_zone_times, format_duration, format_zone_range,
    overlapping_zone_times, parse_zone_definitions, parse_zone_times, safe_cast,
    sport_of, speed_to_pace, zone_label, _fmt_pace,
)

PLAN_EVENT_CATEGORY = "WORKOUT"

WEEKDAYS_DE = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]

TARGET_KINDS = ("power", "hr", "pace")

# Anzeige der Zieleinheiten, wie Intervals.icu sie im workout_doc liefert.
RELATIVE_UNIT_LABELS = {
    "%ftp": "% FTP",
    "%mmp": "% MMP",
    "%lthr": "% LTHR",
    "%hr": "% HFmax",
    "%pace": "% Schwellen-Pace",
    "w": " W",
    "bpm": " bpm",
    "rpm": " rpm",
}

ZONE_UNITS = {"power_zone": "power", "hr_zone": "hr", "pace_zone": "pace"}

TARGET_TYPE_LABELS = {"POWER": "Leistung", "HR": "Herzfrequenz", "PACE": "Pace", "AUTO": "automatisch"}

# Unterhalb dieses Anteils der Schwelle gilt ein Schritt als Erholung (Rückfall,
# wenn die Bezugsgrösse unbekannt ist).
RECOVERY_THRESHOLD_PCT = 65

# Drei Stufen je Bezugsgrösse: (Obergrenze Erholung, Obergrenze Grundlage) in %.
# Früher hiess alles ab 65 % „Belastung“, auch ein Grundlagenschritt mit 70 % FTP
# (im echten Plan 5 von 13 „Belastung“-Schritten zwischen 55 und 75 %).
#   %FTP   – Coggan: Z1 bis 55 %, Z2 56–75 %
#   %LTHR  – Coggan-HF: Z1 bis 68 %, Z2 69–83 %
#   %HFmax – dieselben Grenzen umgerechnet (LTHR ≈ 90 % HFmax): 61 / 75 %
#   %Pace  – Intervals.icu-Pace-Zonen: Z1 bis 77,5 %, Z2 bis 87,7 % der Schwelle
STEP_INTENSITY_BANDS = {
    "%ftp": (55.0, 75.0),
    "%mmp": (55.0, 75.0),
    "%lthr": (68.0, 83.0),
    "%hr": (61.0, 75.0),
    "%pace": (77.5, 87.7),
}


# =========================================================================
# Auswahl & Grunddaten
# =========================================================================

def select_planned_workouts(events, oldest: str, newest: str) -> list:
    """Nur geplante Workouts im Zeitraum [oldest, newest], chronologisch sortiert.

    Rennen, Notizen oder Krankheitstage stehen ebenfalls im Kalender, gehören aber
    nicht in diese Datei.
    """
    selected = []
    for event in events or []:
        if not isinstance(event, dict):
            continue
        if str(event.get("category") or "").upper() != PLAN_EVENT_CATEGORY:
            continue
        date = str(event.get("start_date_local") or "")[:10]
        if len(date) != 10 or not (oldest <= date <= newest):
            continue
        selected.append(event)
    selected.sort(key=lambda e: (str(e.get("start_date_local") or ""), str(e.get("name") or "")))
    return selected


def _cell(value) -> str:
    """Text für eine Tabellenzelle: Pipes und Zeilenumbrüche zerbrechen sonst die Tabelle."""
    text = " ".join(str(value if value is not None else "").split())
    return text.replace("|", "/") or "-"


def _intensity_fraction(raw):
    """IF als Bruchteil. Intervals.icu liefert `icu_intensity` in Prozent."""
    value = safe_cast(raw, float)
    if value is None:
        return None
    return value / 100.0 if value > 5 else value


def _reference_values(event: dict, doc: dict, profile: dict, sport: str) -> dict:
    """Bezugswerte für Prozentziele: Workout → Kalendereintrag → Athletenprofil.

    Das workout_doc trägt die Werte, mit denen Intervals.icu das Workout selbst
    berechnet hat. Nur wo sie fehlen, wird auf das Profil zurückgegriffen.
    """
    sport_profile = (profile or {}).get(sport) or {}
    if sport == "running":
        profile_ftp = sport_profile.get("run_ftp")
    else:
        # Auf der Rolle gilt die Indoor-FTP, draussen die Outdoor-FTP.
        indoor = event.get("indoor") is True or event.get("type") == "VirtualRide"
        profile_ftp = (sport_profile.get("ftp_indoor") if indoor else sport_profile.get("ftp_outdoor")) \
            or sport_profile.get("ftp")

    def first(*values):
        for value in values:
            number = safe_cast(value, float)
            if number:
                return number
        return None

    return {
        "ftp": first(doc.get("ftp"), event.get("icu_ftp"), event.get("ftp"), profile_ftp),
        "lthr": first(doc.get("lthr"), event.get("lthr"), sport_profile.get("lthr")),
        "max_hr": first(doc.get("max_hr"), event.get("max_hr"), sport_profile.get("max_hr")),
        "threshold_speed": first(doc.get("threshold_pace"), event.get("threshold_pace"),
                                 sport_profile.get("threshold_speed")),
    }


def _profile_zone_bounds(profile: dict, sport: str, refs: dict) -> dict:
    """Zonengrenzen aus dem Profil, umgerechnet auf die Bezugswerte des Workouts."""
    sport_profile = (profile or {}).get(sport) or {}
    # Leistungs- und Pace-Zonen sind Prozentwerte. Ohne Bezugswert blieben sie
    # unumgerechnet und würden als „55–75 W" ausgegeben — dann lieber gar keine Angabe.
    return {
        "power": (parse_zone_definitions(sport_profile.get("power_zones"),
                                         sport_profile.get("power_zone_names"), refs["ftp"])
                  if refs.get("ftp") else {}),
        "hr": parse_zone_definitions(sport_profile.get("hr_zones"),
                                     sport_profile.get("hr_zone_names")),
        "pace": (parse_zone_definitions(sport_profile.get("pace_zones"),
                                        sport_profile.get("pace_zone_names"),
                                        refs["threshold_speed"])
                 if refs.get("threshold_speed") else {}),
    }


# =========================================================================
# Zielangaben
# =========================================================================

def _num(value) -> str:
    """Zahl ohne überflüssige Nachkommastellen."""
    number = safe_cast(value, float)
    if number is None:
        return str(value)
    return f"{number:.0f}" if abs(number - round(number)) < 0.05 else f"{number:.1f}"


def _whole(value) -> str:
    """Absolutwert in Watt oder bpm: Nachkommastellen täuschen hier nur Genauigkeit vor.

    Kaufmännisch gerundet, mit Toleranz für Gleitkomma-Reste: 70 % von 165 ergibt
    rechnerisch 115,4999… und soll trotzdem 116 lauten.
    """
    return str(math.floor(float(value) + 0.5 + 1e-9))


def _range_values(spec: dict):
    """(start, end) einer Zielangabe; bei Einzelwert sind beide gleich."""
    if not isinstance(spec, dict):
        return None, None
    value = safe_cast(spec.get("value"), float)
    if value is not None:
        return value, value
    start = safe_cast(spec.get("start"), float)
    end = safe_cast(spec.get("end"), float)
    if start is None and end is None:
        return None, None
    return (start if start is not None else end), (end if end is not None else start)


def _join_range(start: str, end: str, ramp: bool) -> str:
    if start == end:
        return start
    return f"{start}→{end}" if ramp else f"{start}–{end}"


def _format_relative(spec: dict, ramp: bool) -> str:
    start, end = _range_values(spec)
    if start is None:
        return ""
    units = str(spec.get("units") or "").lower()
    if units in ZONE_UNITS:
        return _join_range(f"Z{_num(start)}", f"Z{_num(end)}", ramp)
    label = RELATIVE_UNIT_LABELS.get(units, f" {spec.get('units')}" if spec.get("units") else "")
    return _join_range(_num(start), _num(end), ramp) + label


def _pace_str(speed_ms) -> str:
    return _fmt_pace(speed_to_pace(speed_ms)) if speed_ms else ""


def _format_absolute(kind: str, spec: dict, resolved, refs: dict, bounds: dict, ramp: bool) -> str:
    """Absolutwert eines Ziels (Watt, bpm, min/km) — leer, wenn nicht sicher bestimmbar."""
    units = str((spec or {}).get("units") or "").lower()
    start, end = _range_values(spec)

    if units in ZONE_UNITS:
        if start is None or end is None:
            return ""
        zone_bounds = bounds.get(ZONE_UNITS[units]) or {}
        unit = {"power": "W", "hr": "bpm", "pace": "s/km"}[ZONE_UNITS[units]]
        low_zone = zone_bounds.get(f"Z{int(round(min(start, end)))}")
        high_zone = zone_bounds.get(f"Z{int(round(max(start, end)))}")
        if not (low_zone and high_zone):
            return ""
        # Bei einer Zonenspanne (Z2–Z3) von der Unter- bis zur Obergrenze.
        return format_zone_range({"span": (low_zone[0], high_zone[1])}, "span", unit)

    # Von Intervals.icu bereits aufgelöste Werte (resolve=true) haben Vorrang.
    if kind in ("power", "hr") and isinstance(resolved, dict):
        r_start, r_end = _range_values(resolved)
        if r_start is not None:
            unit = " W" if kind == "power" else " bpm"
            return _join_range(_whole(r_start), _whole(r_end), ramp) + unit

    if start is None:
        return ""

    if kind == "power":
        if units == "w":
            return _join_range(_whole(start), _whole(end), ramp) + " W"
        if units == "%ftp" and refs.get("ftp"):
            ftp = refs["ftp"]
            return _join_range(_whole(start / 100.0 * ftp), _whole(end / 100.0 * ftp), ramp) + " W"
    elif kind == "hr":
        if units == "bpm":
            return _join_range(_whole(start), _whole(end), ramp) + " bpm"
        base = refs.get("lthr") if units == "%lthr" else refs.get("max_hr") if units == "%hr" else None
        if base:
            return _join_range(_whole(start / 100.0 * base), _whole(end / 100.0 * base), ramp) + " bpm"
    elif kind == "pace":
        if units == "%pace" and refs.get("threshold_speed"):
            speed = refs["threshold_speed"]
            return _join_range(_pace_str(speed * start / 100.0), _pace_str(speed * end / 100.0), ramp)
    return ""


def format_step_targets(step: dict, refs: dict, bounds: dict) -> dict:
    """Relative und absolute Ziele eines Schritts, dazu die Kadenz.

    Ein Schritt kann mehrere Ziele zugleich tragen (etwa Leistung und Kadenz, oder
    Pace mit HF-Obergrenze). Alle werden ausgegeben, getrennt durch „·".
    """
    ramp = bool(step.get("ramp"))
    relative, absolute = [], []
    for kind in TARGET_KINDS:
        spec = step.get(kind)
        if not isinstance(spec, dict):
            continue
        rel = _format_relative(spec, ramp)
        if rel:
            relative.append(rel)
        abs_value = _format_absolute(kind, spec, step.get(f"_{kind}"), refs, bounds, ramp)
        if abs_value:
            absolute.append(abs_value)

    cadence = ""
    if isinstance(step.get("cadence"), dict):
        c_start, c_end = _range_values(step["cadence"])
        if c_start is not None:
            cadence = _join_range(_num(c_start), _num(c_end), ramp) + " rpm"

    return {"relative": " · ".join(relative), "absolute": " · ".join(absolute), "cadence": cadence}


def _step_percent(step: dict):
    """Höchster relativer Zielwert in Prozent der Schwelle — für die Einordnung."""
    return _step_percent_with_unit(step)[0]


def _step_percent_with_unit(step: dict):
    """(Prozentwert, Einheit) des ersten relativen Ziels, sonst (None, None)."""
    for kind in TARGET_KINDS:
        spec = step.get(kind)
        units = str((spec or {}).get("units") or "").lower() if isinstance(spec, dict) else ""
        if units.startswith("%"):
            start, end = _range_values(spec)
            if start is not None:
                return max(start, end if end is not None else start), units
    return None, None


def step_intensity_label(percent, units: str) -> str:
    """Erholung / Grundlage / Belastung je nach Bezugsgrösse."""
    band = STEP_INTENSITY_BANDS.get(str(units or "").lower())
    if band is None:
        return "Erholung" if percent < RECOVERY_THRESHOLD_PCT else "Belastung"
    recovery_up, endurance_up = band
    if percent <= recovery_up:
        return "Erholung"
    if percent <= endurance_up:
        return "Grundlage"
    return "Belastung"


def _step_label(step: dict) -> str:
    if step.get("warmup"):
        return "Warm-up"
    if step.get("cooldown"):
        return "Cool-down"
    if step.get("freeride"):
        return "Freie Fahrt"
    if step.get("maxeffort"):
        return "Maximalbelastung"
    label = "Rampe" if step.get("ramp") else None
    percent, units = _step_percent_with_unit(step)
    if percent is not None:
        kind = step_intensity_label(percent, units)
        return f"{label} ({kind})" if label else kind
    return label or "Abschnitt"


# =========================================================================
# Schrittfolge
# =========================================================================

def _step_duration(step: dict):
    """Dauer eines Schritts in Sekunden inklusive aller Wiederholungen; None, wenn unbekannt."""
    children = step.get("steps")
    if isinstance(children, list) and children:
        total = 0
        for child in children:
            child_dur = _step_duration(child) if isinstance(child, dict) else None
            if child_dur is None:
                return None
            total += child_dur
        reps = safe_cast(step.get("reps"), int) or 1
        return total * reps
    return safe_cast(step.get("duration"), int)


def _fmt_step_length(seconds, distance=None) -> str:
    """Kompakte Dauer: 30s, 8min, 2:30min, 1h15min — oder Distanz bei Streckenschritten."""
    if seconds is None:
        dist = safe_cast(distance, float)
        if dist:
            return f"{dist / 1000.0:.2f} km" if dist >= 1000 else f"{dist:.0f} m"
        return "-"
    seconds = int(seconds)
    if seconds < 60:
        return f"{seconds}s"
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}h{minutes:02d}min" if minutes else f"{hours}h"
    return f"{minutes}:{secs:02d}min" if secs else f"{minutes}min"


def _fmt_clock(seconds) -> str:
    if seconds is None:
        return "-"
    minutes, secs = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}"


def flatten_workout_steps(steps, refs: dict, bounds: dict = None, prefix: str = "",
                          start_sec=0, depth: int = 0) -> list:
    """Macht aus der verschachtelten Schrittfolge eine Tabelle.

    Wiederholungsblöcke erscheinen als eigene Zeile mit Gesamtdauer; ihre Schritte
    folgen darunter mit Nummern wie „2.1" und der Startzeit des ersten Durchgangs.
    Nach einem Schritt ohne Zeitangabe (etwa nach Distanz) ist die Startzeit der
    Folgeschritte unbekannt und wird als „-" ausgegeben statt geschätzt.
    """
    bounds = bounds or {}
    rows = []
    cursor = start_sec
    number = 0

    for step in steps or []:
        if not isinstance(step, dict):
            continue
        number += 1
        label_no = f"{prefix}{number}"
        note_parts = []
        if step.get("text"):
            note_parts.append(str(step["text"]))
        if step.get("until_lap_press"):
            note_parts.append("bis Rundentaste")

        children = step.get("steps")
        if isinstance(children, list) and children:
            reps = safe_cast(step.get("reps"), int) or 1
            total = _step_duration(step)
            one_round = (total // reps) if (total is not None and reps) else None
            if reps > 1 and one_round:
                note_parts.insert(0, f"je Durchgang {_fmt_step_length(one_round)}")
            rows.append({
                "number": label_no, "start_sec": cursor, "depth": depth, "is_block": True,
                "label": f"{reps}× Wiederholung" if reps > 1 else "Block",
                "reps": reps, "length": _fmt_step_length(total),
                "relative": "", "absolute": "", "cadence": "", "note": "; ".join(note_parts),
            })
            rows.extend(flatten_workout_steps(children, refs, bounds, prefix=f"{label_no}.",
                                              start_sec=cursor, depth=depth + 1))
            cursor = (cursor + total) if (cursor is not None and total is not None) else None
            continue

        duration = safe_cast(step.get("duration"), int)
        targets = format_step_targets(step, refs, bounds)
        rows.append({
            "number": label_no, "start_sec": cursor, "depth": depth, "is_block": False,
            "label": _step_label(step), "reps": 1,
            "length": _fmt_step_length(duration, step.get("distance")),
            "relative": targets["relative"], "absolute": targets["absolute"],
            "cadence": targets["cadence"], "note": "; ".join(note_parts),
        })
        cursor = (cursor + duration) if (cursor is not None and duration is not None) else None

    return rows


def compact_structure(steps, refs: dict, bounds: dict = None) -> str:
    """Einzeiler für die Übersicht: `10min 125→188 W · 3× (8min 263 W / 4min 138 W)`."""
    bounds = bounds or {}
    parts = []
    for step in steps or []:
        if not isinstance(step, dict):
            continue
        children = step.get("steps")
        if isinstance(children, list) and children:
            inner = compact_structure(children, refs, bounds).replace(" · ", " / ")
            reps = safe_cast(step.get("reps"), int) or 1
            parts.append(f"{reps}× ({inner})" if reps > 1 else f"({inner})")
            continue
        targets = format_step_targets(step, refs, bounds)
        target = targets["absolute"] or targets["relative"]
        if step.get("freeride") and not target:
            target = "frei"
        length = _fmt_step_length(safe_cast(step.get("duration"), int), step.get("distance"))
        parts.append(f"{length} {target}".strip())
    return " · ".join(parts)


# =========================================================================
# Einzelnes Workout
# =========================================================================

def extract_planned_workout(event: dict, profile: dict = None) -> dict:
    """Bereitet einen Kalendereintrag für den Bericht auf."""
    doc = event.get("workout_doc") if isinstance(event.get("workout_doc"), dict) else {}
    sport = sport_of(event.get("type"))
    refs = _reference_values(event, doc, profile, sport)
    bounds = _profile_zone_bounds(profile, sport, refs)
    steps = doc.get("steps") if isinstance(doc.get("steps"), list) else []

    start = str(event.get("start_date_local") or "")
    date = start[:10]
    try:
        weekday = WEEKDAYS_DE[datetime.strptime(date, "%Y-%m-%d").weekday()]
    except ValueError:
        weekday = ""
    time_of_day = start[11:16] if len(start) >= 16 and start[11:16] != "00:00" else ""

    duration = (safe_cast(event.get("moving_time"), int) or safe_cast(doc.get("duration"), int)
                or (_step_duration({"steps": steps}) if steps else None))
    joules = safe_cast(event.get("joules"), float)
    description = str(event.get("description") or doc.get("description") or "").strip()

    zone_times = {
        "power": parse_zone_times(doc.get("zoneTimes")),
        "hr": parse_zone_times(doc.get("hrZoneTimes")),
        "pace": parse_zone_times(doc.get("paceZoneTimes")),
    }

    return {
        "id": str(event.get("id") or ""),
        "date": date,
        "weekday": weekday,
        "time": time_of_day,
        "sport": sport,
        "type": str(event.get("type") or ""),
        "name": str(event.get("name") or "Unbenanntes Workout"),
        "description": description,
        "indoor": event.get("indoor") if isinstance(event.get("indoor"), bool) else None,
        "duration_sec": duration,
        "distance_m": safe_cast(event.get("distance"), float) or safe_cast(doc.get("distance"), float),
        "training_load": safe_cast(event.get("icu_training_load"), int),
        "intensity_factor": _intensity_fraction(event.get("icu_intensity")),
        "work_kj": round(joules / 1000.0) if joules else None,
        "target": str(event.get("target") or doc.get("target") or "").upper(),
        "tags": [str(t) for t in (event.get("tags") or []) if t],
        "refs": refs,
        "bounds": bounds,
        # Grenzen stehen in den Zonendefinitionen, die sprechenden Namen nur im Profil.
        "zone_names": {key: ((profile or {}).get(sport) or {}).get(f"{key}_zone_names")
                       for key in TARGET_KINDS},
        "steps": flatten_workout_steps(steps, refs, bounds),
        "structure": compact_structure(steps, refs, bounds),
        "zone_times": {k: v for k, v in zone_times.items() if v},
    }


# =========================================================================
# Markdown
# =========================================================================

def _fmt_refs(refs: dict, sport: str) -> str:
    parts = []
    if refs.get("ftp"):
        parts.append(f"{'Lauf-FTP' if sport == 'running' else 'FTP'} {_num(refs['ftp'])} W")
    if refs.get("lthr"):
        parts.append(f"LTHR {_num(refs['lthr'])} bpm")
    if refs.get("max_hr"):
        parts.append(f"HFmax {_num(refs['max_hr'])} bpm")
    if sport == "running" and refs.get("threshold_speed"):
        parts.append(f"Schwellen-Pace {_pace_str(refs['threshold_speed'])}")
    # Kein „|" als Trenner: Der Text steht auch in Tabellenzellen.
    return " · ".join(parts) or "-"


def _plan_reading_guide() -> list:
    return [
        "\n## 🧭 Lesehilfe für die Analyse\n",
        "- Diese Datei ist das **Soll**: die im Intervals.icu-Kalender geplanten Workouts. "
        "Das **Ist** steht in `gemini_quick_export.md` (einzelne Einheiten) und "
        "`gemini_training_history.md` (Langzeit-Entwicklung).",
        "- **Ziel relativ** ist die Vorgabe des Plans (z. B. % FTP, % LTHR, Zone). "
        "**Ziel absolut** ist daraus mit den angegebenen Bezugswerten berechnet — so lässt "
        "sich der Plan direkt mit gefahrenen Watt, Herzfrequenzen und Pace vergleichen.",
        "- **TSS / IF** sind die von Intervals.icu geschätzten Planwerte der Einheit.",
        "- Bei **Wiederholungen** steht die Gesamtdauer des Blocks in der Blockzeile; die "
        "Startzeiten der Unterschritte gelten für den ersten Durchgang.",
    ]


def _md_zone_times(workout: dict) -> list:
    md = []
    titles = (("power", "Leistungs-Zonen", "W"), ("hr", "Herzfrequenz-Zonen", "bpm"),
              ("pace", "Pace-Zonen", "s/km"))
    zone_names = workout.get("zone_names") or {}
    for key, title, unit in titles:
        zones = (workout.get("zone_times") or {}).get(key)
        if not zones:
            continue
        exclusive = exclusive_zone_times(zones)
        total = sum(exclusive.values())
        if total <= 0:
            continue
        bounds = apply_zone_names((workout.get("bounds") or {}).get(key) or {},
                                  zone_names.get(key))
        md.append(f"#### Geplante Zeit in {title}")
        md.append("| Zone | Bereich | Dauer | Anteil |")
        md.append("| :--- | :--- | :--- | :--- |")
        for zone_id, secs in exclusive.items():
            if not secs:
                continue
            md.append(f"| {zone_label(bounds, zone_id)} | {format_zone_range(bounds, zone_id, unit) or '-'} "
                      f"| {format_duration(secs)} | {secs / total * 100:.0f} % |")
        for zone_id, secs in overlapping_zone_times(zones).items():
            if secs:
                md.append(f"| *{zone_id} (überlappt)* | *innerhalb der Zonen oben* "
                          f"| {format_duration(secs)} | {secs / total * 100:.0f} % |")
        md.append("")
    return md


def _md_workout(idx: int, workout: dict) -> list:
    sport_label = "🏃 Lauf" if workout["sport"] == "running" else "🚴 Rad"
    when = f"{workout['weekday']} {workout['date']}".strip()
    if workout.get("time"):
        when += f", {workout['time']} Uhr"

    md = [f"## {sport_label} Workout {idx}: {_cell(workout['name'])} ({when})"]
    md.append(f"*Kalender-ID: `{workout.get('id') or '-'}` | Typ: {workout.get('type') or '-'} "
              f"| Quelle: Intervals.icu-Kalender*\n")

    indoor = workout.get("indoor")
    environment = "Indoor" if indoor is True else "Outdoor" if indoor is False else "-"
    dist = workout.get("distance_m")
    if_value = workout.get("intensity_factor")

    md.append("| Merkmal | Wert | Merkmal | Wert |")
    md.append("| :--- | :--- | :--- | :--- |")
    md.append(f"| **Geplante Dauer** | {format_duration(workout.get('duration_sec')) if workout.get('duration_sec') else '-'} "
              f"| **Distanz** | {f'{dist / 1000.0:.1f} km' if dist else '-'} |")
    md.append(f"| **Geplanter TSS** | {workout.get('training_load') or '-'} "
              f"| **Geplanter IF** | {f'{if_value:.2f}' if if_value is not None else '-'} |")
    work = f"{workout['work_kj']} kJ" if workout.get("work_kj") else "-"
    md.append(f"| **Arbeit** | {work} | **Umgebung** | {environment} |")
    target = TARGET_TYPE_LABELS.get(workout.get("target"), workout.get("target") or "-")
    md.append(f"| **Zielvorgabe** | {target} | **Bezugswerte** | {_fmt_refs(workout['refs'], workout['sport'])} |")
    if workout.get("tags"):
        md.append(f"| **Tags** | {_cell(', '.join(workout['tags']))} | | |")
    md.append("")

    if workout.get("structure"):
        md.append(f"**Struktur kompakt:** {workout['structure']}\n")

    if workout.get("description"):
        md.append("### 📝 Beschreibung (wie im Kalender)")
        md.append("```text")
        md.append(workout["description"].replace("```", "'''"))
        md.append("```\n")

    steps = workout.get("steps") or []
    if steps:
        md.append(f"### ⏱ Ablauf ({sum(1 for s in steps if not s['is_block'])} Schritte)")
        md.append("| # | Start | Abschnitt | Dauer | Ziel relativ | Ziel absolut | Kadenz | Hinweis |")
        md.append("| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |")
        for row in steps:
            indent = "↳ " * row["depth"]
            label = f"**{row['label']}**" if row["is_block"] else row["label"]
            md.append(f"| {row['number']} | {_fmt_clock(row['start_sec'])} | {indent}{label} "
                      f"| {row['length']} | {_cell(row['relative'])} | {_cell(row['absolute'])} "
                      f"| {_cell(row['cadence'])} | {_cell(row['note'])} |")
        md.append("")
    else:
        md.append("*Kein strukturierter Ablauf hinterlegt — maßgeblich ist die Beschreibung oben.*\n")

    md.extend(_md_zone_times(workout))
    md.append("---\n")
    return md


def build_plan_markdown(workouts: list, profile: dict, oldest: str, newest: str,
                        generated_at: datetime = None) -> str:
    """Markdown-Dossier der geplanten Workouts für Google NotebookLM & Gemini.

    Auch ohne Workouts im Zeitraum entsteht eine Datei — mit einem klaren Hinweis.
    Sonst stünde in Drive weiter der alte Plan und die KI hielte ihn für aktuell.
    """
    generated = (generated_at or datetime.now()).strftime("%Y-%m-%d %H:%M")
    try:
        days = (datetime.strptime(newest, "%Y-%m-%d") - datetime.strptime(oldest, "%Y-%m-%d")).days + 1
    except (TypeError, ValueError):
        days = None
    span = f"{oldest} bis {newest}" + (f" ({days} Tage)" if days else "")
    workouts = list(workouts or [])

    md = ["# 📅 Intervals.icu Trainingsplan (geplante Workouts für KI & NotebookLM)",
          f"*Generiert am: {generated} | Zeitraum: {span} | Geplante Workouts: {len(workouts)}*"]
    md.extend(_plan_reading_guide())

    cyc = (profile or {}).get("cycling") or {}
    run = (profile or {}).get("running") or {}
    md.append("\n## 👤 Bezugswerte aus dem Athletenprofil\n")
    md.append("*Gelten für Workouts, die selbst keine Bezugswerte mitbringen.*\n")
    weight = cyc.get("weight_kg") or run.get("weight_kg")
    if weight:
        body = (profile or {}).get("body") or {}
        stand = f" (Stand {body['weight_date']})" if body.get("weight_date") else ""
        md.append(f"- **Gewicht**: {weight:.1f} kg{stand}")
    ftp_parts = []
    for label, value in (("FTP draussen", cyc.get("ftp_outdoor")), ("FTP drinnen", cyc.get("ftp_indoor"))):
        if value:
            ftp_parts.append(f"{label} {_num(value)} W" + (f" ({value / weight:.2f} W/kg)" if weight else ""))
    if ftp_parts:
        rest = _fmt_refs({'lthr': cyc.get('lthr'), 'max_hr': cyc.get('max_hr')}, 'cycling')
        md.append(f"- **Rad**: {' · '.join(ftp_parts)}" + (f" · {rest}" if rest != "-" else ""))
    else:
        md.append(f"- **Rad**: {_fmt_refs({'ftp': cyc.get('ftp'), 'lthr': cyc.get('lthr'), 'max_hr': cyc.get('max_hr')}, 'cycling')}")
    md.append(f"- **Lauf**: {_fmt_refs({'ftp': run.get('run_ftp'), 'lthr': run.get('lthr'), 'max_hr': run.get('max_hr'), 'threshold_speed': run.get('threshold_speed')}, 'running')}")
    md.append("\n---\n")

    if not workouts:
        md.append(f"> **Keine geplanten Workouts** zwischen {oldest} und {newest} im "
                  "Intervals.icu-Kalender.\n")
        return "\n".join(md) + "\n"

    md.append("## 🗓 Übersicht\n")
    md.append("| # | Datum | Tag | Sport | Workout | Dauer | TSS | IF | Struktur |")
    md.append("| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |")
    for idx, workout in enumerate(workouts, 1):
        sport = "🏃 Lauf" if workout["sport"] == "running" else "🚴 Rad"
        if_value = workout.get("intensity_factor")
        md.append(f"| {idx} | {workout['date']} | {workout['weekday']} | {sport} | {_cell(workout['name'])} "
                  f"| {format_duration(workout['duration_sec']) if workout.get('duration_sec') else '-'} "
                  f"| {workout.get('training_load') or '-'} "
                  f"| {f'{if_value:.2f}' if if_value is not None else '-'} | {_cell(workout.get('structure'))} |")
    md.append("\n---\n")

    for idx, workout in enumerate(workouts, 1):
        md.extend(_md_workout(idx, workout))

    return "\n".join(md) + "\n"
