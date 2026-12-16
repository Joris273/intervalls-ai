"""Konfiguration und Konstanten für die Intervals.icu AI-Exporter Android-App."""

APP_NAME = "Intervals.icu AI Export"
VERSION = "1.5.5 Mobile (Flet)"

API_BASE = "https://intervals.icu/api/v1"

# Aktivitäts-Filter
OUTDOOR_RIDE_TYPES = {"Ride", "GravelRide", "MountainBikeRide"}
RUN_TYPES = {"Run", "VirtualRun", "TrailRun"}
VALID_ACTIVITY_TYPES = ({"Ride", "VirtualRide", "GravelRide", "MountainBikeRide", "Indoor"} | RUN_TYPES)

# Dateinamen für Exporte und Caching
SECURE_CONFIG_FILE = "intervals_config_secure.bin"
MD_DATA_FILE_NAME = "gemini_training_history.md"
CACHE_FILE_NAME = "intervals_history_cache.json"
OLD_DATA_FILE_NAME = "gemini_training_data.json"
QUICK_DATA_FILE_NAME = "gemini_quick_export.json"
QUICK_MD_DATA_FILE_NAME = "gemini_quick_export.md"
PLAN_MD_DATA_FILE_NAME = "gemini_training_plan.md"   # Geplante Workouts aus dem Kalender
# Seit 1.5.0, jeweils eigene Dateien (die bisherigen bleiben unverändert):
DETAIL_MD_DATA_FILE_NAME = "gemini_training_details.md"   # Einzeleinheiten der letzten N Wochen
SPECIAL_MD_DATA_FILE_NAME = "gemini_spezial_export.md"    # frei gewählter Zeitraum, je Lauf neu

# Google Drive
#
# Im Quellcode stehen bewusst KEINE Zugangsdaten. Seit 1.5.1 erzeugt der Build aus
# einer Datei ausserhalb des Repositorys das Modul `oauth_builtin` (siehe
# prepare_bundle.py), damit Freunde Drive ohne eigenes Google-Cloud-Projekt verbinden
# können. Eigene Zugangsdaten aus den Einstellungen haben Vorrang.
GDRIVE_DEFAULT_FOLDER_NAME = "NotebookLM_Intervals"
GDRIVE_SCOPES = ["https://www.googleapis.com/auth/drive.file"]

# HRV-Kontext-Faktoren für die Schnellauswahl (Bottom-Sheet)
HRV_CONTEXT_FACTORS = {
    "Konsum": [
        ("alcohol_previous_evening", "🍷 Alkohol (Vorabend)"),
        ("late_caffeine", "☕ Spätes Koffein"),
        ("heavy_late_meal", "🍽 Schweres/spätes Essen"),
    ],
    "Gesundheit": [
        ("illness", "🤒 Infekt / Krankheit"),
        ("medication_vaccine", "💊 Medikament / Impfung"),
    ],
    "Stress & Umwelt": [
        ("psychological_stress", "😰 Psychischer Stress"),
        ("dehydration", "💧 Dehydration"),
        ("heat", "🔥 Hitze"),
        ("travel_altitude", "✈ Reise / Zeitzone / Höhe"),
    ],
}

# --- Farbpalette (Material 3, dunkles Schema) ---
# Sekundärtexte lagen zuvor auf GREY_500/GREY_400 und verfehlten auf der
# Kartenfläche #1A1B22 den WCAG-AA-Kontrast von 4.5:1. TEXT_MUTED erreicht ~7:1.
COLOR_SURFACE = "#1A1B22"
COLOR_BACKGROUND = "#121318"
COLOR_OUTLINE = "#2E303A"
TEXT_MUTED = "#B9BDC6"
TEXT_PRIMARY = "#E4E6EC"

# Kleinste im UI verwendete Schriftgröße. Alles darunter ist auf einem
# Smartphone-Display nicht mehr zuverlässig lesbar.
FONT_SIZE_SMALL = 12

# Standard-Profilwerte
DEFAULT_CONFIG = {
    "api_key": "",
    "athlete_id": "",
    # Gewicht, FTP und Lauf-Schwellen kommen bei jedem Export aus Intervals.icu.
    # Diese drei Werte sind nur ein Rückfall und bleiben ohne Eintrag leer — ein
    # erfundener Standard (früher 190 bpm / 30 Jahre / VO2max 50) landete sonst als
    # scheinbar echter Wert im Bericht.
    "max_hr": "",
    "age": "",
    "vo2max": "",
    "quick_count": "5",
    "time_range": "3 Monate",
    "include_wellness": True,
    # Die JSON-Datei ist ein maschinenlesbares Zusatzformat. Für NotebookLM und
    # Gemini genügen die Markdown-Dateien, deshalb standardmässig aus.
    "export_json": False,
    # Tage, die der Trainingsplan-Export vorausschaut (heute eingeschlossen).
    "plan_days_ahead": "14",
    # Wochen, die das Detailarchiv umfasst (8, 12 oder 16).
    "detail_weeks": "12",
    "theme_mode": "dark",
    "gdrive_folder_name": GDRIVE_DEFAULT_FOLDER_NAME,
    "gdrive_folder_id": "",
    "gdrive_auto_sync": True,
}
