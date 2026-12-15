import customtkinter as ctk
import json
import os
import time
import threading
import traceback
import requests
from requests.auth import HTTPBasicAuth
from datetime import datetime, timedelta
from tkinter import filedialog, messagebox

from cryptography.fernet import Fernet

# --- Reine Auswerte-/Analyse-Logik (testbar, ohne GUI) ---
import intervals_analysis as analysis

# --- Gemeinsame Bausteine mit der Android-Version ---
import app_paths
import export_support
import secure_store

# --- Konfiguration & Konstanten ---
APP_NAME = "Intervals.icu AI-Exporter"
VERSION = "6.4 (Tagesaktuelles Profil)"

# Konfiguration liegt im Benutzerdatenverzeichnis. Zuvor war der Pfad relativ und
# landete damit im jeweiligen Arbeitsverzeichnis: Beim Start der gepackten .exe aus
# einem schreibgeschützten Ordner schlug das Speichern fehl, und je nach Startort
# fand die App ihre eigenen Einstellungen nicht wieder.
CONFIG_FILE = app_paths.data_file("intervals_config_secure.bin")
OLD_CONFIG_FILE = "intervals_config.json"
MD_DATA_FILE_NAME = "gemini_training_history.md"      # Markdown-Export für NotebookLM
CACHE_FILE_NAME = "intervals_history_cache.json"      # Inkrementeller Cache
OLD_DATA_FILE_NAME = "gemini_training_data.json"      # Altes JSON-Format
QUICK_DATA_FILE_NAME = "gemini_quick_export.json"    # Neuer kompakter JSON-Export
QUICK_MD_DATA_FILE_NAME = "gemini_quick_export.md"    # Neuer detaillierter Markdown-Export für NotebookLM
PLAN_MD_DATA_FILE_NAME = "gemini_training_plan.md"    # Geplante Workouts aus dem Kalender

API_BASE = "https://intervals.icu/api/v1"

# Vorlauf der Wellness-Abfrage im Quick-Export. Der Zeitraum dient der Baseline-
# Berechnung (HRV/Ruhe-HF/Schlaf im Verhältnis zum eigenen Normalwert); ausgegeben
# werden im Dossier nur die Tage rund um die exportierten Einheiten. Zuvor lag der
# Vorlauf bei drei Tagen und reichte für keine Baseline aus.
WELLNESS_LEAD_DAYS = 42

# Zeitraum, gegen den eine einzelne Einheit im Quick-Export eingeordnet wird.
REFERENCE_DAYS = 90

# Zeitraum, in dem der Schnellabruf nach neuen Einheiten sucht. 30 Tage sind
# reichlich bemessen für den eigentlichen Zweck ("direkt nach dem Training") und
# kosten trotzdem nur einen einzigen Aufruf.
QUICKSYNC_LOOKBACK_DAYS = 30

# Höchstzahl der Einheiten, die ein Schnellabruf auf einmal verarbeitet. Beim
# allerersten Einsatz ist der Cache leer, dann gälten alle Einheiten der letzten
# 30 Tage als neu — ohne Obergrenze würde aus dem Schnellabruf ein langer Lauf.
QUICKSYNC_MAX_ACTIVITIES = 5

# --- Aktivitäts-Filter (App-spezifisch) ---
RUN_TYPES = analysis.RUN_TYPES
VALID_ACTIVITY_TYPES = ({"Ride", "VirtualRide", "GravelRide", "MountainBikeRide", "Indoor"}
                        | RUN_TYPES)
# Analyse-Konstanten leben in intervals_analysis (Single Source of Truth, testbar).
OUTDOOR_RIDE_TYPES = analysis.OUTDOOR_RIDE_TYPES

# --- HRV-Kontext-Faktoren (nicht-trainingsbedingte Einflüsse auf die HRV) ---
# Schlaf bewusst NICHT enthalten: kommt bereits gemessen aus den Wellness-Daten.
# Struktur: Gruppenname -> Liste von (key, Label).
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

ctk.set_appearance_mode("Dark")
ctk.set_default_color_theme("blue")

import intervals_api
from intervals_api import (
    IntervalsApiService, IntervalsApiError, friendly_error, _zone_definitions,
    API_BASE, VALID_ACTIVITY_TYPES, OUTDOOR_RIDE_TYPES, RUN_TYPES,
)

friendly_http_message = intervals_api._message_for_status
parse_retry_after = intervals_api.IntervalsApiService._retry_after_seconds


def get_crypto_key():
    """Liefert den Installationsschlüssel für die verschlüsselte Konfiguration.

    Früher wurde der Schlüssel aus Hostname und Prozessorbezeichnung abgeleitet. Nach
    einem Hardware-Wechsel passte er nicht mehr und die gespeicherten Einstellungen
    waren verloren. Jetzt ein Zufallsschlüssel pro Installation; Altbestände werden
    in `load_config` über den Migrationspfad weiterhin gelesen.
    """
    return secure_store.load_or_create_key(app_paths.app_data_dir())

class IntervalsFetcherApp(ctk.CTk):
    def __init__(self):
        super().__init__()

        self.title(f"{APP_NAME} v{VERSION}")
        self.geometry("980x720")
        self.minsize(900, 640)

        # Variablen
        self.athlete_id_var = ctk.StringVar()
        self.api_key_var = ctk.StringVar()
        self.path_var = ctk.StringVar(value=app_paths.exports_dir())

        # Profil: Gewicht, FTP (draussen/drinnen) und Lauf-Schwellen kommen bei jedem
        # Export tagesaktuell aus Intervals.icu. Max HR, Alter und VO2max sind nur ein
        # Rückfall, falls Intervals.icu keinen Wert hat — ohne Eintrag bleiben sie leer.
        self.max_hr_var = ctk.StringVar(value="")
        self.age_var = ctk.StringVar(value="")
        self.vo2max_var = ctk.StringVar(value="")
        self.profile_summary_var = ctk.StringVar(
            value="Wird beim nächsten Abruf aus Intervals.icu geladen.")
        # Gefüllt bei jedem API-Login (get_session_and_id).
        self.sport_thresholds = {"cycling": {}, "running": {}}
        self._athlete_values = {}
        self._body_metrics = {}
        self.time_range_var = ctk.StringVar(value="3 Monate")
        self.include_wellness_var = ctk.BooleanVar(value=True)  # Garmin-Gesundheitsdaten einbeziehen
        # Die JSON-Datei ist ein maschinenlesbares Zusatzformat. Für NotebookLM und
        # Gemini genügen die Markdown-Dateien, deshalb standardmässig aus.
        self.export_json_var = ctk.BooleanVar(value=False)
        # Wie weit der Trainingsplan-Export vorausschaut (Tage ab heute).
        self.plan_days_var = ctk.StringVar(value=str(export_support.PLAN_DAYS_DEFAULT))
        self.appearance_var = ctk.StringVar(value="Dark")

        # Quick Export Variablen
        self.quick_count_var = ctk.StringVar(value="5")  # Anzahl auszulesender letzter Einheiten
        self.recent_acts_data = []   # Meta-Daten der letzten N Einheiten
        self.checkbox_vars = []      # BoolVars der Auswahl-Checkboxen
        self.deep_checkbox_vars = [] # BoolVars für Tiefen-Analyse je Einheit
        self.context_factors_data = [] # je Einheit: {"tags": [...], "note": ""}
        self.checkbox_widgets = []   # UI-Widgets (Auswahl)
        self.context_buttons = []    # "⚙ Kontext"-Buttons je Einheit (für Badge-Update)
        self.nav_buttons = {}        # Sidebar-Navigationsbuttons
        self.views = {}              # Content-Frames je View

        self.is_running = False
        self.cancel_requested = False   # kooperatives Abbruch-Flag für lange Abrufe
        self._cancel_btn = None         # Button, der während eines Laufs als "Abbrechen" dient

        self.api_service = IntervalsApiService()
        self._current_session = None

        self.load_config()
        self.create_widgets()

    def _ensure_export_path_writable(self) -> bool:
        """Prüft vor dem Start von Tasks, ob das Zielverzeichnis existiert und beschreibbar ist."""
        target_dir = (self.path_var.get() or "").strip()
        if not target_dir:
            self.safe_messagebox("Fehler", "Kein Speicherort für den Export angegeben.", is_error=True)
            return False
        try:
            os.makedirs(target_dir, exist_ok=True)
            test_file = os.path.join(target_dir, ".write_test.tmp")
            with open(test_file, "w", encoding="utf-8") as f:
                f.write("ok")
            if os.path.exists(test_file):
                os.remove(test_file)
            return True
        except Exception as ex:
            self.safe_messagebox(
                "Speicherort nicht beschreibbar",
                f"In das gewählte Verzeichnis kann nicht geschrieben werden:\n{target_dir}\n\n"
                f"Fehler: {ex}\n\n"
                f"Bitte prüfe die Schreibrechte oder wähle einen anderen Ordner.",
                is_error=True
            )
            return False

    # =========================================================
    # --- GUI-AUFBAU (Seitenleisten-Layout) ---
    # =========================================================
    def create_widgets(self):
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)

        self._build_sidebar()

        # Content-Container (rechts oben) + Status-Leiste (rechts unten)
        self.main_container = ctk.CTkFrame(self, fg_color="transparent")
        self.main_container.grid(row=0, column=1, sticky="nsew", padx=16, pady=(12, 0))
        self.main_container.grid_rowconfigure(0, weight=1)
        self.main_container.grid_columnconfigure(0, weight=1)

        # Views als gestapelte Frames (via tkraise umgeschaltet)
        self.views["quick"] = self._build_quick_view()
        self.views["history"] = self._build_history_view()
        self.views["settings"] = self._build_settings_view()
        for view in self.views.values():
            view.grid(row=0, column=0, sticky="nsew")

        self._build_statusbar()
        self._refresh_status_pills()
        self._show_view("quick")
        self.safe_log("System bereit. Wähle links eine Funktion.")

    def _build_sidebar(self):
        sidebar = ctk.CTkFrame(self, width=196, corner_radius=0)
        sidebar.grid(row=0, column=0, rowspan=2, sticky="nsew")
        sidebar.grid_rowconfigure(5, weight=1)  # Spacer schiebt unteren Block nach unten

        ctk.CTkLabel(sidebar, text="🚴 Intervals.icu", font=("Roboto", 19, "bold")).grid(row=0, column=0, padx=16, pady=(18, 0))
        ctk.CTkLabel(sidebar, text="NotebookLM Sync", font=("Roboto", 12), text_color="gray").grid(row=1, column=0, padx=16, pady=(0, 18))

        nav = [("quick", "⚡  Quick-Sync"), ("history", "📚  Historie"), ("settings", "⚙  Einstellungen")]
        for i, (key, label) in enumerate(nav):
            btn = ctk.CTkButton(sidebar, text=label, anchor="w", height=38, corner_radius=8,
                                fg_color="transparent", text_color=("gray10", "gray90"),
                                hover_color=("gray70", "gray25"), font=("Roboto", 13),
                                command=lambda k=key: self._show_view(k))
            btn.grid(row=2 + i, column=0, padx=10, pady=3, sticky="ew")
            self.nav_buttons[key] = btn

        # Unterer Block: Athlete-ID-Status + Appearance
        self.sidebar_athlete_label = ctk.CTkLabel(sidebar, text="Athlet: –", font=("Roboto", 11), text_color="gray")
        self.sidebar_athlete_label.grid(row=6, column=0, padx=16, pady=(0, 4), sticky="w")
        ctk.CTkLabel(sidebar, text="Darstellung", font=("Roboto", 11), text_color="gray").grid(row=7, column=0, padx=16, pady=(0, 0), sticky="w")
        ctk.CTkOptionMenu(sidebar, variable=self.appearance_var, values=["Dark", "Light", "System"],
                          command=self._change_appearance, width=164, height=28).grid(row=8, column=0, padx=16, pady=(2, 16))

    def _view_header(self, parent, title, subtitle=None, show_pills=False):
        hdr = ctk.CTkFrame(parent, fg_color="transparent")
        hdr.pack(fill="x", padx=2, pady=(0, 8))
        hdr.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(hdr, text=title, font=("Roboto", 19, "bold")).grid(row=0, column=0, sticky="w")
        if show_pills:
            pills = ctk.CTkFrame(hdr, fg_color="transparent")
            pills.grid(row=0, column=1, sticky="e")
            self.badge_icu_pill = ctk.CTkLabel(
                pills, text="⚪ Intervals.icu", font=("Roboto", 11, "bold"),
                fg_color=("gray85", "gray22"), corner_radius=10, padx=10, pady=2)
            self.badge_icu_pill.pack(side="left", padx=(0, 6))
            self.badge_drive_pill = ctk.CTkLabel(
                pills, text="📁 Zielordner", font=("Roboto", 11),
                fg_color=("gray85", "gray22"), corner_radius=10, padx=10, pady=2)
            self.badge_drive_pill.pack(side="left")
        if subtitle:
            ctk.CTkLabel(hdr, text=subtitle, font=("Roboto", 11), text_color="gray").grid(
                row=1, column=0, columnspan=2, sticky="w", pady=(1, 0))

    def _refresh_status_pills(self):
        """Aktualisiert die kompakten Verbindungs- und Zielordner-Badges im Hauptfenster."""
        has_key = bool((self.api_key_var.get() or "").strip())
        athlete = (self.athlete_id_var.get() or "").strip()
        if hasattr(self, "badge_icu_pill"):
            if athlete:
                self.badge_icu_pill.configure(
                    text=f"🟢 Intervals.icu ({athlete})",
                    fg_color=("#C8E6C9", "#1B5E20"), text_color=("#1B5E20", "#E8F5E9"))
            elif has_key:
                self.badge_icu_pill.configure(
                    text="🟢 Intervals.icu: Key bereit",
                    fg_color=("#C8E6C9", "#1B5E20"), text_color=("#1B5E20", "#E8F5E9"))
            else:
                self.badge_icu_pill.configure(
                    text="🟠 Intervals.icu: Key fehlt",
                    fg_color=("#FFE0B2", "#4E342E"), text_color=("#E65100", "#FFCC80"))

        if hasattr(self, "badge_drive_pill"):
            target = (self.path_var.get() or "").strip()
            folder_label = os.path.basename(target.rstrip("\\/")) or target or "Standard"
            if len(folder_label) > 22:
                folder_label = "…" + folder_label[-20:]
            is_drive = any(k in target.lower() for k in ("drive", "google", "cloud"))
            prefix = "☁️ Drive/Sync:" if is_drive else "📁 Export:"
            self.badge_drive_pill.configure(text=f"{prefix} {folder_label}")

    def _build_quick_view(self):
        view = ctk.CTkFrame(self.main_container, fg_color="transparent")
        self._view_header(view, "⚡ Quick-Sync & Trainingsexport", show_pills=True)

        # Zeile 1: 2-Spalten-Grid für die Direkt-Aktionen (Schnellabruf + Trainingsplan)
        top_grid = ctk.CTkFrame(view, fg_color="transparent")
        top_grid.pack(fill="x", padx=2, pady=(0, 6))
        top_grid.grid_columnconfigure(0, weight=3)
        top_grid.grid_columnconfigure(1, weight=2)

        self.btn_quicksync = ctk.CTkButton(
            top_grid, text="⚡ Nach dem Training – neue Einheiten exportieren", height=36,
            command=self.start_quicksync_thread,
            fg_color="#7B1FA2", hover_color="#6A1B9A",
            font=("Roboto", 13, "bold"))
        self.btn_quicksync.grid(row=0, column=0, sticky="ew", padx=(0, 4))

        self.btn_plan_export = ctk.CTkButton(
            top_grid, text="📅 Trainingsplan exportieren",
            height=36, command=self.start_plan_export_thread,
            fg_color="transparent", border_width=1,
            border_color="#7B1FA2", text_color=("gray10", "gray90"),
            hover_color=("gray80", "gray25"), font=("Roboto", 12))
        self.btn_plan_export.grid(row=0, column=1, sticky="ew", padx=(4, 0))

        # Zeile 2: Kompakte Steuerleiste (Anzahl + Laden + Auswahl exportieren)
        fetch_row = ctk.CTkFrame(view, fg_color="transparent")
        fetch_row.pack(fill="x", padx=2, pady=(0, 6))
        self.btn_fetch_recent = ctk.CTkButton(
            fetch_row, text="🔄 Letzte Trainings laden", height=34,
            command=self.fetch_recent_activities_thread,
            fg_color="#1976D2", hover_color="#1565C0", font=("Roboto", 12, "bold"))
        self.btn_fetch_recent.pack(side="left", padx=(0, 8))
        ctk.CTkLabel(fetch_row, text="Anzahl:", font=("Roboto", 12), text_color="gray").pack(side="left", padx=(0, 4))
        ctk.CTkOptionMenu(fetch_row, variable=self.quick_count_var, values=["5", "10", "15"],
                          width=66, height=30).pack(side="left")

        self.btn_export_quick = ctk.CTkButton(
            fetch_row, text="🚀 Ausgewählte Einheiten exportieren", height=34,
            command=self.start_quick_export_thread,
            fg_color="green", hover_color="darkgreen",
            font=("Roboto", 13, "bold"), state="disabled")
        self.btn_export_quick.pack(side="right", fill="x", expand=True, padx=(10, 0))

        # Zeile 3: Kompakte Tabellen-Kopfzeile + feste Tabellen-Ansicht
        tbl_hdr = ctk.CTkFrame(view, fg_color=("gray85", "gray20"), corner_radius=6, height=26)
        tbl_hdr.pack(fill="x", padx=2, pady=(0, 2))
        tbl_hdr.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(tbl_hdr, text="Datum  ·  Training / Typ", font=("Roboto", 11, "bold"),
                     anchor="w").grid(row=0, column=0, sticky="w", padx=(12, 6), pady=2)
        ctk.CTkLabel(tbl_hdr, text="Dauer", font=("Roboto", 11, "bold"), width=60,
                     anchor="e").grid(row=0, column=1, padx=4, pady=2)
        ctk.CTkLabel(tbl_hdr, text="Wert / NP", font=("Roboto", 11, "bold"), width=86,
                     anchor="e").grid(row=0, column=2, padx=4, pady=2)
        ctk.CTkLabel(tbl_hdr, text="TSS", font=("Roboto", 11, "bold"), width=54,
                     anchor="e").grid(row=0, column=3, padx=4, pady=2)
        ctk.CTkLabel(tbl_hdr, text="Status", font=("Roboto", 11, "bold"), width=58,
                     anchor="center").grid(row=0, column=4, padx=4, pady=2)
        ctk.CTkLabel(tbl_hdr, text="🔬 / ⚙", font=("Roboto", 11, "bold"), width=82,
                     anchor="center").grid(row=0, column=5, padx=(4, 12), pady=2)

        self.recent_list_frame = ctk.CTkScrollableFrame(view, fg_color=("gray92", "gray14"), label_text="", height=250)
        self.recent_list_frame.pack(fill="both", expand=True, padx=2, pady=(0, 4))
        ctk.CTkLabel(self.recent_list_frame,
                     text="Noch keine Trainings geladen — oben auf „🔄 Letzte Trainings laden“ oder „⚡ Nach dem Training“ klicken.",
                     text_color="gray", font=("Roboto", 12)).pack(pady=24)
        return view

    def _build_history_view(self):
        view = ctk.CTkFrame(self.main_container, fg_color="transparent")
        self._view_header(view, "📚 Historien-Export (Langzeit-Dossier)",
                          "Erzeugt gemini_training_history.md mit Monats-Trends, MMP-Kurven & Belastungsbilanz.")

        card = ctk.CTkFrame(view)
        card.pack(fill="x", padx=2, pady=(0, 10))
        card.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(card, text="Zeitraum:", font=("Roboto", 13, "bold")).grid(
            row=0, column=0, sticky="w", padx=(14, 8), pady=12)
        self.range_dropdown = ctk.CTkOptionMenu(
            card, variable=self.time_range_var,
            values=["1 Monat", "3 Monate", "6 Monate", "1 Jahr"], width=140, height=32)
        self.range_dropdown.grid(row=0, column=1, sticky="w", padx=4, pady=12)

        self.btn_reset = ctk.CTkButton(
            card, text="⚠️ Cache leeren", command=self.clear_cache,
            fg_color="transparent", border_width=1, border_color="#D32F2F",
            text_color=("#B71C1C", "#EF9A9A"), hover_color=("gray85", "gray25"),
            width=130, height=34)
        self.btn_reset.grid(row=0, column=2, padx=(6, 6), pady=12)

        self.btn_start_bulk = ctk.CTkButton(
            card, text="🚀 Gesamten Abruf starten", command=self.start_bulk_thread,
            fg_color="green", hover_color="darkgreen", font=("Roboto", 13, "bold"),
            width=210, height=34)
        self.btn_start_bulk.grid(row=0, column=3, padx=(6, 14), pady=12)
        return view

    def _build_settings_view(self):
        view = ctk.CTkFrame(self.main_container, fg_color="transparent")
        self._view_header(view, "⚙ Einstellungen & Konfiguration",
                          "Einmalige Einrichtung von API-Key, Zielordner und Export-Regeln (verschlüsselt gespeichert).")

        # --- Zeile 1: 2-Spalten-Grid für API-Zugang & Zielordner ---
        top_cfg = ctk.CTkFrame(view)
        top_cfg.pack(fill="x", padx=2, pady=(0, 8))
        top_cfg.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(top_cfg, text="🔑 API-Key", anchor="w", font=("Roboto", 12, "bold")).grid(
            row=0, column=0, padx=(14, 8), pady=(10, 6), sticky="w")
        self.entry_pass = ctk.CTkEntry(top_cfg, textvariable=self.api_key_var, show="*", height=30)
        self.entry_pass.grid(row=0, column=1, pady=(10, 6), sticky="ew")
        ctk.CTkLabel(top_cfg, text="Athlet-ID", anchor="w", font=("Roboto", 12)).grid(
            row=0, column=2, padx=(12, 6), pady=(10, 6), sticky="w")
        self.entry_athlete_id = ctk.CTkEntry(top_cfg, textvariable=self.athlete_id_var, state="readonly",
                                             fg_color="gray30", width=110, height=30)
        self.entry_athlete_id.grid(row=0, column=3, padx=(0, 14), pady=(10, 6), sticky="w")

        ctk.CTkLabel(top_cfg, text="📁 Zielordner", anchor="w", font=("Roboto", 12, "bold")).grid(
            row=1, column=0, padx=(14, 8), pady=(4, 10), sticky="w")
        ctk.CTkLabel(top_cfg, textvariable=self.path_var, text_color="silver", anchor="w",
                     font=("Roboto", 11)).grid(row=1, column=1, columnspan=2, sticky="ew", pady=(4, 10))
        ctk.CTkButton(top_cfg, text="Ordner wählen…", command=self.choose_directory,
                      width=110, height=28).grid(row=1, column=3, padx=(0, 14), pady=(4, 10))

        # --- Zeile 2: Export- & Filter-Regeln (2-Spalten-Grid) ---
        rules_box = ctk.CTkFrame(view)
        rules_box.pack(fill="x", padx=2, pady=(0, 8))
        rules_box.grid_columnconfigure(0, weight=1)
        rules_box.grid_columnconfigure(1, weight=1)

        ctk.CTkCheckBox(rules_box, text="❤️ Gesundheitsdaten (Schlaf/HRV/Ruhe-HF)",
                        variable=self.include_wellness_var, font=("Roboto", 12)).grid(
            row=0, column=0, sticky="w", padx=14, pady=(10, 6))
        ctk.CTkCheckBox(rules_box, text="📄 Zusätzlich JSON-Datei erzeugen",
                        variable=self.export_json_var, font=("Roboto", 12)).grid(
            row=0, column=1, sticky="w", padx=14, pady=(10, 6))

        plan_row = ctk.CTkFrame(rules_box, fg_color="transparent")
        plan_row.grid(row=1, column=0, sticky="w", padx=14, pady=(4, 10))
        ctk.CTkLabel(plan_row, text="📅 Trainingsplan-Vorschau:", font=("Roboto", 12)).pack(side="left")
        ctk.CTkOptionMenu(plan_row, variable=self.plan_days_var, width=68, height=28,
                          values=[str(d) for d in export_support.PLAN_DAYS_OPTIONS]).pack(side="left", padx=6)
        ctk.CTkLabel(plan_row, text="Tage", font=("Roboto", 12)).pack(side="left")

        ctk.CTkButton(rules_box, text="💾 Einstellungen speichern", command=self.save_config,
                      width=180, height=32, fg_color="#1976D2", hover_color="#1565C0",
                      font=("Roboto", 12, "bold")).grid(row=1, column=1, sticky="e", padx=14, pady=(4, 10))

        # --- Zeile 3: Einklappbares Panel für Athletenprofil & manuelle Rückfallwerte (Progressive Disclosure) ---
        self.profile_panel_open = False
        self.btn_toggle_profile = ctk.CTkButton(
            view, text="▸ 👤 Athletenprofil & manuelle Rückfallwerte anzeigen",
            anchor="w", height=30, fg_color=("gray86", "gray18"),
            text_color=("gray15", "gray85"), hover_color=("gray78", "gray25"),
            font=("Roboto", 12), command=self._toggle_profile_panel)
        self.btn_toggle_profile.pack(fill="x", padx=2, pady=(0, 4))

        self.profile_box = ctk.CTkFrame(view)
        self.profile_box.grid_columnconfigure(6, weight=1)
        ctk.CTkLabel(self.profile_box, textvariable=self.profile_summary_var, text_color="silver",
                     font=("Roboto", 11), justify="left", anchor="w", wraplength=740).grid(
            row=0, column=0, columnspan=7, sticky="w", padx=14, pady=(8, 4))
        ctk.CTkLabel(self.profile_box, text="Optionale Rückfallwerte (falls in Intervals.icu leer):",
                     text_color="gray", font=("Roboto", 11)).grid(
            row=1, column=0, columnspan=7, sticky="w", padx=14, pady=(0, 2))
        for i, (label, var) in enumerate([("Max HR", self.max_hr_var), ("Alter", self.age_var),
                                          ("VO2max", self.vo2max_var)]):
            ctk.CTkLabel(self.profile_box, text=label, anchor="w", font=("Roboto", 11)).grid(
                row=2, column=i * 2, sticky="w", padx=(14 if i == 0 else 10, 4), pady=(2, 10))
            ctk.CTkEntry(self.profile_box, textvariable=var, width=68, height=28).grid(
                row=2, column=i * 2 + 1, sticky="w", pady=(2, 10))
        return view

    def _toggle_profile_panel(self):
        if self.profile_panel_open:
            self.profile_box.pack_forget()
            self.btn_toggle_profile.configure(text="▸ 👤 Athletenprofil & manuelle Rückfallwerte anzeigen")
        else:
            self.profile_box.pack(fill="x", padx=2, pady=(0, 6))
            self.btn_toggle_profile.configure(text="▾ 👤 Athletenprofil & manuelle Rückfallwerte ausblenden")
        self.profile_panel_open = not self.profile_panel_open

    def _build_statusbar(self):
        bar = ctk.CTkFrame(self, fg_color="transparent")
        bar.grid(row=1, column=1, sticky="nsew", padx=16, pady=(4, 10))
        bar.grid_columnconfigure(0, weight=1)

        # Zeile 0: schlanke 1-Zeilen-Statusleiste + Prozent + 📂 + Accordion „Details / Protokoll anzeigen"
        line = ctk.CTkFrame(bar, fg_color="transparent")
        line.grid(row=0, column=0, sticky="ew")
        line.grid_columnconfigure(0, weight=1)
        self.status_var = ctk.StringVar(value="System bereit.")
        ctk.CTkLabel(line, textvariable=self.status_var, anchor="w", justify="left",
                     font=("Roboto", 11), text_color="gray").grid(row=0, column=0, sticky="ew")
        self.progress_label = ctk.CTkLabel(line, text="", width=44, font=("Roboto", 11), text_color="gray")
        self.progress_label.grid(row=0, column=1, padx=(6, 0))
        ctk.CTkButton(line, text="📂", width=30, height=24, fg_color="transparent", border_width=1,
                      text_color=("gray10", "gray90"), command=self.open_export_folder).grid(row=0, column=2, padx=(6, 0))
        self.btn_log_toggle = ctk.CTkButton(
            line, text="▸ Details / Protokoll anzeigen", width=176, height=24, fg_color="transparent",
            border_width=1, text_color=("gray10", "gray90"), font=("Roboto", 11), command=self._toggle_log)
        self.btn_log_toggle.grid(row=0, column=3, padx=(6, 0))

        # Zeile 1: dünne Progressbar
        self.progressbar = ctk.CTkProgressBar(bar, height=6)
        self.progressbar.grid(row=1, column=0, sticky="ew", pady=(4, 0))
        self.progressbar.set(0)

        # Zeile 2: detailliertes Debug-/Konsolen-Protokoll – standardmäßig eingeklappt
        self.log_textbox = ctk.CTkTextbox(bar, height=110, state="disabled", font=("Consolas", 11))
        self.log_textbox.grid(row=2, column=0, sticky="ew", pady=(6, 0))
        self.log_visible = False
        self.log_textbox.grid_remove()

    def _toggle_log(self):
        if self.log_visible:
            self.log_textbox.grid_remove()
            self.btn_log_toggle.configure(text="▸ Details / Protokoll anzeigen")
        else:
            self.log_textbox.grid()
            self.btn_log_toggle.configure(text="▾ Details / Protokoll ausblenden")
        self.log_visible = not self.log_visible

    def _show_view(self, key):
        self.views[key].tkraise()
        for k, btn in self.nav_buttons.items():
            btn.configure(fg_color=("gray75", "gray28") if k == key else "transparent")

    def _change_appearance(self, mode):
        ctk.set_appearance_mode(mode)
        self.save_config()

    # --- Hilfs- & UI-Funktionen ---
    def safe_log(self, message):
        def update_log():
            self.status_var.set(message)  # schlanke Statuszeile zeigt die letzte Meldung
            self.log_textbox.configure(state="normal")
            self.log_textbox.insert("end", f"{datetime.now().strftime('%H:%M:%S')} | {message}\n")
            self.log_textbox.see("end")
            self.log_textbox.configure(state="disabled")
        self.after(0, update_log)

    def safe_progress(self, value):
        def update():
            self.progressbar.set(value)
            self.progress_label.configure(text=f"{int(round(value * 100))} %")
        self.after(0, update)

    def open_export_folder(self):
        """Öffnet den konfigurierten Speicherort im Datei-Explorer."""
        path = self.path_var.get()
        if path and os.path.isdir(path):
            try:
                os.startfile(path)  # Windows
            except Exception as e:
                self.safe_messagebox("Fehler", f"Ordner konnte nicht geöffnet werden:\n{e}", True)
        else:
            self.safe_messagebox("Hinweis", "Kein gültiger Speicherort gesetzt.")

    def set_global_ui_state(self, running):
        def update_btns():
            state = "disabled" if running else "normal"
            # Der aktive Abbrechen-Button bleibt bedienbar (wird separat verwaltet).
            quicksync_btn = getattr(self, "btn_quicksync", None)
            plan_btn = getattr(self, "btn_plan_export", None)
            for btn in (self.btn_fetch_recent, self.btn_start_bulk, self.btn_reset, quicksync_btn, plan_btn):
                if btn and btn is not self._cancel_btn:
                    btn.configure(state=state)
            # Quick-Export nur aktiv, wenn nicht laufend UND Auswahl vorhanden
            if self.btn_export_quick is not self._cancel_btn:
                if running:
                    self.btn_export_quick.configure(state="disabled")
                elif len(self.checkbox_widgets) > 0:
                    self.btn_export_quick.configure(state="normal")
        self.after(0, update_btns)

    def request_cancel(self):
        """Vom Abbrechen-Button aufgerufen: signalisiert den Worker-Schleifen den Abbruch."""
        if self.is_running:
            self.cancel_requested = True
            self.safe_log("⏳ Abbruch angefordert – stoppe nach der aktuellen Einheit...")

    def _apply_cancel_mode(self, button, on):
        """Schaltet einen Start-Button zwischen Normal- und Abbrechen-Modus um."""
        if on:
            button._orig_cfg = (button.cget("text"), button.cget("command"),
                                button.cget("fg_color"), button.cget("hover_color"))
            button.configure(text="⛔ Abbrechen", command=self.request_cancel,
                             fg_color="#D32F2F", hover_color="#B71C1C", state="normal")
        elif hasattr(button, "_orig_cfg"):
            text, cmd, fg, hover = button._orig_cfg
            button.configure(text=text, command=cmd, fg_color=fg, hover_color=hover)

    def _begin_task(self, cancel_btn=None):
        """Startet einen Worker: Flags setzen, UI sperren, optional einen Button als Abbrechen anbieten."""
        self.cancel_requested = False
        self.is_running = True
        self._cancel_btn = cancel_btn
        self.set_global_ui_state(True)
        if cancel_btn is not None:
            self.after(0, lambda: self._apply_cancel_mode(cancel_btn, True))

    def _end_task(self):
        """Beendet einen Worker: Abbrechen-Button zurücksetzen, UI entsperren."""
        self.is_running = False
        cancel_btn = self._cancel_btn
        if cancel_btn is not None:
            self.after(0, lambda b=cancel_btn: self._apply_cancel_mode(b, False))
        self._cancel_btn = None
        self.set_global_ui_state(False)

    def safe_messagebox(self, title, message, is_error=False):
        self.after(0, lambda: messagebox.showerror(title, message) if is_error else messagebox.showinfo(title, message))

    def _profile_int(self, var, default):
        """Liest einen Profil-Wert als int; fällt bei leerer/ungültiger Eingabe auf default zurück."""
        try:
            return int(float(str(var.get()).strip().replace(",", ".")))
        except (ValueError, TypeError, AttributeError):
            return default

    def _profile_float(self, var, default):
        """Liest einen Profil-Wert als float; fällt bei leerer/ungültiger Eingabe auf default zurück."""
        try:
            return float(str(var.get()).strip().replace(",", "."))
        except (ValueError, TypeError, AttributeError):
            return default

    @staticmethod
    def _format_pace(sec_per_km) -> str:
        """Sekunden/km → "m:ss" (für die Anzeige des Laufprofils)."""
        if not sec_per_km or sec_per_km <= 0:
            return ""
        sec = int(round(sec_per_km))
        return f"{sec // 60}:{sec % 60:02d}"

    def _apply_sport_settings(self, athlete_data, session=None, athlete_id=None):
        """Übernimmt Schwellen und Körperwerte tagesaktuell aus Intervals.icu.

        Läuft bei jedem API-Login, also vor jedem Export. Die Auswertung der
        sportSettings ist dieselbe wie in der App (`intervals_api.parse_athlete_settings`).
        """
        parsed = intervals_api.parse_athlete_settings(athlete_data)
        self.sport_thresholds = parsed["thresholds"]
        self._athlete_values = parsed["athlete"]
        if session is not None and athlete_id:
            self._body_metrics = self.api_service.fetch_body_metrics(
                session, athlete_id, log_cb=self.safe_log)
        summary = self._profile_summary_text(self._current_profile())
        self.after(0, lambda s=summary: self.profile_summary_var.set(s))

    @staticmethod
    def _profile_summary_text(profile: dict) -> str:
        """Kurzfassung des tagesaktuellen Profils für die Einstellungen."""
        cyc = profile.get("cycling") or {}
        run = profile.get("running") or {}
        body = profile.get("body") or {}
        parts = []
        if cyc.get("weight_kg"):
            stand = f" ({body['weight_date']})" if body.get("weight_date") else ""
            parts.append(f"Gewicht {cyc['weight_kg']:.1f} kg{stand}")
        if cyc.get("ftp_outdoor") or cyc.get("ftp_indoor"):
            parts.append(f"FTP draussen {cyc.get('ftp_outdoor') or '-'} W / "
                         f"drinnen {cyc.get('ftp_indoor') or '-'} W")
        if run.get("run_ftp"):
            parts.append(f"Lauf-FTP {run['run_ftp']} W")
        if run.get("threshold_pace_sec_per_km"):
            parts.append(f"Schwellen-Pace {IntervalsFetcherApp._format_pace(run['threshold_pace_sec_per_km'])}/km")
        if cyc.get("vo2max"):
            parts.append(f"VO2max {cyc['vo2max']:g}")
        if cyc.get("max_hr"):
            parts.append(f"Max HR {cyc['max_hr']}")
        if cyc.get("age"):
            parts.append(f"Alter {cyc['age']}")
        return "Aktuell aus Intervals.icu: " + (" · ".join(parts) if parts else "keine Werte")

    def choose_directory(self):
        dir_ = filedialog.askdirectory()
        if dir_:
            self.path_var.set(dir_)
            self.save_config()

    def clear_cache(self):
        cache_path = os.path.join(self.path_var.get(), CACHE_FILE_NAME)
        md_path = os.path.join(self.path_var.get(), MD_DATA_FILE_NAME)
        old_path = os.path.join(self.path_var.get(), OLD_DATA_FILE_NAME)

        has_any = os.path.exists(cache_path) or os.path.exists(md_path) or os.path.exists(old_path)
        if not has_any:
            messagebox.showinfo("Info", "Kein Cache gefunden.")
            return
        if messagebox.askyesno("Cache löschen?", "Historien-Cache wirklich löschen?\nDas erzwingt einen kompletten Neu-Download beim nächsten Bulk-Export."):
            try:
                for p in (cache_path, md_path, old_path):
                    if os.path.exists(p):
                        os.remove(p)
                self.safe_log("--- CACHE GELÖSCHT ---")
                messagebox.showinfo("Gelöscht", "Cache erfolgreich bereinigt.")
            except Exception as e:
                messagebox.showerror("Fehler", f"Fehler beim Löschen: {e}")

    # --- Ver-/Entschlüsselung ---
    def save_config(self):
        config_data = {
            "api_key": self.api_key_var.get(),
            "path": self.path_var.get(),
            "max_hr": self.max_hr_var.get(),
            "age": self.age_var.get(),
            "vo2max": self.vo2max_var.get(),
            "quick_count": self.quick_count_var.get(),
            "time_range": self.time_range_var.get(),
            "include_wellness": self.include_wellness_var.get(),
            "export_json": self.export_json_var.get(),
            "plan_days_ahead": self.plan_days_var.get(),
            "appearance": self.appearance_var.get()
        }
        temp_file = CONFIG_FILE + ".tmp"
        try:
            fernet = Fernet(get_crypto_key())
            encrypted_data = fernet.encrypt(json.dumps(config_data).encode('utf-8'))
            # Atomar schreiben, damit ein Absturz mitten im Schreibvorgang nicht die
            # bestehende Konfiguration zerstört.
            with open(temp_file, "wb") as f:
                f.write(encrypted_data)
            os.replace(temp_file, CONFIG_FILE)
            self.after(0, self._refresh_status_pills)
        except Exception as e:
            self.safe_log(f"Einstellungen konnten nicht gespeichert werden: {e}")
            if os.path.exists(temp_file):
                try:
                    os.remove(temp_file)
                except OSError:
                    pass

    def load_config(self):
        # Konfiguration aus früheren Versionen liegt neben dem Skript bzw. im
        # Arbeitsverzeichnis und wird einmalig ins Datenverzeichnis übernommen.
        app_paths.migrate_legacy_file(
            "intervals_config_secure.bin",
            [os.path.dirname(os.path.abspath(__file__)), os.getcwd()],
        )

        if os.path.exists(CONFIG_FILE):
            try:
                with open(CONFIG_FILE, "rb") as f:
                    encrypted_data = f.read()

                plain, needs_rewrite = secure_store.decrypt_with_migration(
                    encrypted_data, get_crypto_key())
                config = json.loads(plain.decode('utf-8'))

                self.api_key_var.set(config.get("api_key", ""))
                self.path_var.set(config.get("path") or app_paths.exports_dir())
                # FTP, Gewicht und Lauf-Schwellen früherer Versionen werden bewusst
                # ignoriert — sie kommen jetzt tagesaktuell aus Intervals.icu.
                self.max_hr_var.set(config.get("max_hr", ""))
                self.age_var.set(config.get("age", ""))
                self.vo2max_var.set(config.get("vo2max", ""))
                self.quick_count_var.set(config.get("quick_count", "5"))
                self.time_range_var.set(config.get("time_range", "3 Monate"))
                self.include_wellness_var.set(config.get("include_wellness", True))
                self.export_json_var.set(config.get("export_json", False))
                self.plan_days_var.set(str(export_support.normalize_plan_days(
                    config.get("plan_days_ahead"))))
                self.appearance_var.set(config.get("appearance", "Dark"))
                ctk.set_appearance_mode(self.appearance_var.get())

                if needs_rewrite:
                    # Mit dem alten, aus Hardware-Merkmalen abgeleiteten Schlüssel
                    # gelesen: einmalig mit dem Installationsschlüssel neu schreiben.
                    self.save_config()
                return
            except Exception as e:
                self.safe_log(f"Gespeicherte Einstellungen nicht lesbar ({e}). Standardwerte aktiv.")

        if os.path.exists(OLD_CONFIG_FILE):
            try:
                with open(OLD_CONFIG_FILE, "r", encoding="utf-8") as f:
                    config = json.load(f)
                    self.api_key_var.set(config.get("api_key", ""))
                    self.path_var.set(config.get("path", os.getcwd()))
            except Exception:
                pass

    # =========================================================
    # --- CORE API HELPERS ---
    # =========================================================
    def get_session_and_id(self, api_key):
        """Erstellt die Authentifizierungs-Session und holt die Athlete ID."""
        session = self.api_service.create_session(api_key)
        self._current_session = session

        def fetch_with_retry(url, params=None, max_retries=4):
            try:
                return self.api_service.fetch_with_retry(session, url, params=params,
                                                         max_retries=max_retries, log_cb=self.safe_log)
            except IntervalsApiError as e:
                raise RuntimeError(str(e))

        athlete_data = fetch_with_retry(f"{API_BASE}/athlete/0")
        athlete_id = (athlete_data or {}).get("id")
        if not athlete_id:
            raise ValueError("Athlete ID nicht gefunden.")
        athlete_name = athlete_data.get("name", "")
        self.after(0, lambda: self.athlete_id_var.set(athlete_id))
        self.after(0, lambda: self.sidebar_athlete_label.configure(text=f"Athlet: {athlete_name or athlete_id}"))
        self.after(0, self._refresh_status_pills)
        # Schwellen (FTP draussen/drinnen, Lauf) und Körperwerte (Gewicht, VO2max)
        # tagesaktuell übernehmen — jeder Export beginnt mit diesem Login.
        self._apply_sport_settings(athlete_data, session, athlete_id)

        return session, fetch_with_retry, athlete_id

    # =========================================================
    # --- WELLNESS / RECOVERY (Garmin-Sync via intervals.icu) ---
    # =========================================================
    def fetch_wellness_map(self, fetcher, athlete_id, oldest_date, newest_date):
        """Holt tägliche Wellness-/Recovery-Records (von Garmin synchronisiert) und gibt
        eine Map {"YYYY-MM-DD": <kompakter Record>} zurück. Optional: Fehler bricht den
        Export nicht ab, sondern liefert eine leere Map."""
        try:
            records = fetcher(f"{API_BASE}/athlete/{athlete_id}/wellness",
                              params={"oldest": oldest_date, "newest": newest_date})
        except Exception as e:
            self.safe_log(f"Wellness-Abruf fehlgeschlagen (übersprungen): {e}")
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

        self.safe_log(f"Gesundheitsdaten: {len(wellness_map)} Tage geladen (Schlaf/HRV/Ruhe-HF).")
        return wellness_map

    # =========================================================
    # --- OUTDOOR-TIEFEN-ANALYSE (aus sekündlichen Streams) ---
    # =========================================================
    def _is_unstructured_outdoor(self, act: dict, raw_intervals: list) -> bool:
        return analysis.is_unstructured_outdoor(act, raw_intervals)

    def _analyze_streams(self, fetcher, act_id, ftp: int, sport="cycling", threshold_speed=None):
        """Leitet aus den sekündlichen Streams kompakte Kennzahlen ab. Mit Power-Stream
        (Rad oder Stryd-Lauf) → Power-Analyse (Schwelle = sport-FTP). Lauf OHNE Power →
        Pace-Analyse aus `velocity_smooth`. Rohdaten werden NICHT exportiert."""
        # 'pace' ist KEIN gültiger Stream-Typ (HTTP 422) → für Pace immer velocity_smooth.
        types = "watts,heartrate,cadence,time"
        if sport == "running":
            types += ",velocity_smooth"
        try:
            streams = fetcher(f"{API_BASE}/activity/{act_id}/streams", params={"types": types})
        except Exception as e:
            self.safe_log(f"   -> Stream-Abruf fehlgeschlagen: {e}")
            return None

        if not isinstance(streams, list):
            return None

        stream_map = {s.get("type"): s.get("data") for s in streams if isinstance(s, dict)}
        watts = stream_map.get("watts")
        hr = stream_map.get("heartrate")
        cadence = stream_map.get("cadence")

        # 1) Power vorhanden (Rad oder Stryd-Lauf) → leistungsbasierte Analyse.
        if watts and isinstance(watts, list):
            result = {}
            power_curve = self._fetch_power_curve(fetcher, act_id, watts)
            if power_curve:
                result["power_curve"] = power_curve
            result["detected_efforts"] = analysis.detect_efforts(watts, hr, ftp, cadence=cadence)
            result["power_timeseries"] = analysis.downsample_series(watts, hr)
            result["power_distribution"] = analysis.power_histogram(watts)
            
            # Outdoor-Freilauf- und Pacing-Dynamik
            coasting = analysis.compute_coasting_stats(watts)
            if coasting:
                result["coasting_stats"] = coasting
            pacing_segs = analysis.compute_pacing_segments(watts, hr, cadence)
            if pacing_segs:
                result["pacing_segments"] = pacing_segs

            # Läufe mit Stryd-Power verloren bisher die Pace-Auswertung komplett,
            # weil Power- und Pace-Zweig sich gegenseitig ausschlossen. Die
            # Geschwindigkeit liegt im selben Abruf bereits vor.
            speed = stream_map.get("velocity_smooth")
            if sport == "running" and speed and isinstance(speed, list):
                pace_curve = analysis.compute_pace_curve(speed)
                if pace_curve:
                    result["pace_curve"] = pace_curve
                result["pace_distribution"] = analysis.pace_histogram(speed)
            return result

        # 2) Lauf ohne Power → Pace-Analyse aus velocity_smooth (m/s).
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

        return None  # weder Power noch (bei Läufen) Geschwindigkeit verwertbar

    def _fetch_power_curve(self, fetcher, act_id, watts) -> dict:
        """Bestwerte je Standard-Dauer. Bevorzugt die API, sonst aus dem Watt-Stream."""
        curve = self._fetch_power_curve_only(fetcher, act_id)
        return curve or analysis.compute_power_curve(watts)

    def _fetch_power_curve_only(self, fetcher, act_id) -> dict:
        """Holt ausschliesslich die Bestwerte-Kurve — ohne Stream-Download.

        Wird für Einheiten genutzt, die keine volle Tiefenanalyse erhalten (etwa
        strukturierte Indoor-Workouts). Ohne diesen leichten Zusatzaufruf fehlten
        genau die Einheiten in der Bestwerte-Entwicklung, die typischerweise die
        höchsten 5- und 20-Minuten-Werte enthalten.
        """
        if self._current_session is not None:
            return self.api_service.fetch_power_curve_only(
                self._current_session, act_id, log_cb=self.safe_log)
        try:
            return analysis.power_curve_from_response(
                fetcher(f"{API_BASE}/activity/{act_id}/power-curve"))
        except Exception:
            return {}

    def _fetch_hrv_summary(self, fetcher, act_id, activity: dict) -> dict:
        """DFA α1 und Atemfrequenz (nur wenn `stream_types` sie ausweist) — wie in der App."""
        if self._current_session is not None:
            return self.api_service.fetch_hrv_summary(
                self._current_session, act_id, activity, log_cb=self.safe_log)
        if not analysis.wants_hrv_streams(activity):
            return {}
        try:
            streams = fetcher(f"{API_BASE}/activity/{act_id}/streams",
                              params={"types": analysis.HRV_STREAM_REQUEST})
        except Exception:
            return {}
        return analysis.summarize_hrv_streams(streams)

    # =========================================================
    # --- GETEILTE AKTIVITÄTS-VERARBEITUNG ---
    # =========================================================
    def _process_single_activity(self, fetcher, act, wellness_map, do_deep, context=None):
        """Holt Details + Intervalle einer Einheit, extrahiert Metriken und hängt
        Recovery-Kontext, optionalen HRV-Kontext sowie (bei Outdoor/Tiefen-Analyse)
        Stream-Kennzahlen an. `do_deep` kann True/False oder "auto" sein."""
        act_id = act.get("id")
        details = fetcher(f"{API_BASE}/activity/{act_id}")
        intervals_res = fetcher(f"{API_BASE}/activity/{act_id}/intervals")

        raw_intervals = []
        if isinstance(intervals_res, dict):
            raw_intervals = intervals_res.get("icu_intervals", [])
        elif isinstance(intervals_res, list):
            raw_intervals = intervals_res

        if do_deep == "auto":
            do_deep = self._is_unstructured_outdoor(act, raw_intervals)

        sport = analysis.sport_of(act.get("type"))
        deep_analysis = None
        if do_deep:
            # FTP der Einheit (drinnen/draussen, Stand am Trainingstag) — wie in der App.
            profile = self._current_profile()
            ftp = analysis.activity_ftp({**act, **(details or {})}, profile) or 0
            threshold_speed = (profile.get("running") or {}).get("threshold_speed") \
                if sport == "running" else None
            deep_analysis = self._analyze_streams(fetcher, act_id, ftp, sport, threshold_speed)
            if deep_analysis is not None:
                n_eff = len(deep_analysis.get("detected_efforts", []))
                basis = "Pace" if deep_analysis.get("analysis_basis") == "pace" else "Power"
                self.safe_log(f"   -> Tiefen-Analyse ({basis}): {n_eff} Efforts, Kurve & Histogramm erstellt.")
        elif sport != "running":
            # Auch ohne Tiefenanalyse die Bestwerte-Kurve sichern, damit strukturierte
            # Indoor-Workouts in der Leistungsentwicklung nicht fehlen.
            curve = self._fetch_power_curve_only(fetcher, act_id)
            if curve:
                deep_analysis = {"power_curve": curve}

        date_key = str(act.get("start_date_local", ""))[:10]
        wellness_for_date = wellness_map.get(date_key) if wellness_map else None

        # Nur nicht-leeren HRV-Kontext mitgeben
        ctx = None
        if context and (context.get("tags") or context.get("note", "").strip()):
            ctx = {"tags": context.get("tags", []), "note": context.get("note", "").strip()}

        hrv_summary = self._fetch_hrv_summary(fetcher, act_id, {**act, **(details or {})})
        return self.extract_metrics(act, details, raw_intervals,
                                    wellness_for_date=wellness_for_date,
                                    deep_analysis=deep_analysis,
                                    context_factors=ctx,
                                    hrv_summary=hrv_summary)

    # =========================================================
    # --- QUICK EXPORT LOGIK (TAB 1) ---
    # =========================================================
    def fetch_recent_activities_thread(self):
        if self.is_running: return
        api_key = self.api_key_var.get().strip()
        if not api_key:
            self.safe_messagebox("Fehler", "Bitte API Key eingeben.", True)
            return
        self.save_config()
        self._begin_task()
        threading.Thread(target=self._fetch_recent_task, args=(api_key,), daemon=True).start()

    def _fetch_recent_task(self, api_key):
        try:
            count = self._profile_int(self.quick_count_var, 5)
            self.safe_log(f"Frage die letzten {count} Einheiten ab...")
            _, fetcher, athlete_id = self.get_session_and_id(api_key)

            # Zeitfenster großzügig wählen, damit auch bei 15 Einheiten genug Treffer da sind.
            days_back = 45 if count <= 5 else 90
            oldest_iso = (datetime.now() - timedelta(days=days_back)).strftime("%Y-%m-%dT00:00:00")
            activities = fetcher(f"{API_BASE}/athlete/{athlete_id}/activities", params={"oldest": oldest_iso})

            if not activities:
                self.safe_log("Keine Aktivitäten gefunden.")
                return

            valid_acts = [a for a in activities if a.get("type") in VALID_ACTIVITY_TYPES]
            valid_acts.sort(key=lambda x: x.get("start_date_local", ""), reverse=True)

            # Speichere die Top N (Rad + Lauf)
            self.recent_acts_data = valid_acts[:count]
            
            # Aktualisiere das UI im Main-Thread
            self.after(0, self._build_recent_checkboxes)
            self.safe_log(f"{len(self.recent_acts_data)} Einheiten für Auswahl geladen.")
            
        except Exception as e:
            self.safe_log(f"Fehler beim Abruf: {friendly_error(e)}")
        finally:
            self._end_task()

    def _build_recent_checkboxes(self):
        # Frame leeren
        for widget in self.recent_list_frame.winfo_children():
            widget.destroy()

        self.checkbox_vars.clear()
        self.deep_checkbox_vars.clear()
        self.context_factors_data.clear()
        self.checkbox_widgets.clear()
        self.context_buttons.clear()

        if not self.recent_acts_data:
            ctk.CTkLabel(self.recent_list_frame, text="Keine passenden Rad-/Lauf-Einheiten gefunden.", text_color="gray").pack(pady=20)
            return

        cached_ids = {str(a.get("id")) for a in self._load_history_cache()
                      if isinstance(a, dict) and a.get("id") is not None}

        for idx, act in enumerate(self.recent_acts_data):
            sport = analysis.sport_of(act.get("type"))
            icon = "🏃" if sport == "running" else "🚴"
            var = ctk.BooleanVar(value=True)  # standardmäßig alle anhaken
            self.checkbox_vars.append(var)
            # Outdoor (Rad ODER Lauf) ohne geplante Intervalle → Tiefen-Analyse vorschlagen
            auto_deep = act.get("type") in OUTDOOR_RIDE_TYPES or act.get("type") in analysis.OUTDOOR_RUN_TYPES
            deep_var = ctk.BooleanVar(value=auto_deep)
            self.deep_checkbox_vars.append(deep_var)
            self.context_factors_data.append({"tags": [], "note": ""})

            date_str = act.get("start_date_local", "")[:10]
            name = act.get("name", "Unbenannt")
            dur_str = analysis.format_duration(act.get("moving_time") or act.get("elapsed_time"))
            tss_val = analysis.safe_cast(act.get("icu_training_load"), int)
            tss_str = f"TSS {tss_val}" if tss_val is not None else "–"
            is_synced = str(act.get("id")) in cached_ids

            if sport == "running":
                pace = analysis.speed_to_pace(act.get("average_speed"))
                metric_str = f"{self._format_pace(pace)}/km" if pace else "–"
            else:
                np_w = analysis.safe_cast(act.get("icu_weighted_avg_watts") or act.get("icu_average_watts"), int)
                metric_str = f"{np_w} W" if np_w else "–"

            # Kompakte Tabellenzeile: Auswahl+Datum+Titel | Dauer | Wert | TSS | Sync-Status | 🔬 | ⚙
            card = ctk.CTkFrame(self.recent_list_frame, corner_radius=6)
            card.pack(fill="x", pady=2, padx=2)
            card.grid_columnconfigure(0, weight=1)

            cb = ctk.CTkCheckBox(card, text=f"{icon} {date_str} · {name}", variable=var,
                                 font=("Roboto", 12), checkbox_width=18, checkbox_height=18)
            cb.grid(row=0, column=0, sticky="w", padx=(8, 4), pady=4)
            self.checkbox_widgets.append(cb)

            ctk.CTkLabel(card, text=dur_str, text_color="gray", font=("Roboto", 11),
                         width=56, anchor="e").grid(row=0, column=1, padx=4, pady=4)
            ctk.CTkLabel(card, text=metric_str, text_color=("gray20", "gray80"),
                         font=("Roboto", 11, "bold"), width=82, anchor="e").grid(row=0, column=2, padx=4, pady=4)
            ctk.CTkLabel(card, text=tss_str, text_color="gray", font=("Roboto", 11),
                         width=54, anchor="e").grid(row=0, column=3, padx=4, pady=4)

            status_lbl = ctk.CTkLabel(
                card, text="✓ Sync" if is_synced else "Neu",
                font=("Roboto", 10, "bold"), width=50, corner_radius=8,
                fg_color=("#C8E6C9", "#1B5E20") if is_synced else ("#BBDEFB", "#0D47A1"),
                text_color=("#1B5E20", "#A5D6A7") if is_synced else ("#0D47A1", "#90CAF9"))
            status_lbl.grid(row=0, column=4, padx=4, pady=4)

            ctk.CTkCheckBox(card, text="🔬", variable=deep_var, width=36,
                            checkbox_width=16, checkbox_height=16, font=("Roboto", 12)).grid(
                row=0, column=5, padx=(2, 2), pady=4)
            ctx_btn = ctk.CTkButton(card, text="⚙", width=36, height=24, fg_color="transparent",
                                    border_width=1, text_color=("gray10", "gray90"),
                                    command=lambda i=idx: self._open_context_popup(i))
            ctx_btn.grid(row=0, column=6, padx=(2, 8), pady=4)
            self.context_buttons.append(ctx_btn)

        self.btn_export_quick.configure(state="normal")

    def _update_context_badge(self, idx):
        n = len(self.context_factors_data[idx]["tags"])
        note = self.context_factors_data[idx]["note"].strip()
        # Kompakter Button: ⚙ mit Anzahl-Badge bzw. Punkt bei reiner Notiz
        label = f"⚙{n}" if n else ("⚙•" if note else "⚙")
        color = ("#1976D2", "#1565C0") if (n or note) else "transparent"
        self.context_buttons[idx].configure(text=label, fg_color=color)

    def _open_context_popup(self, idx):
        data = self.context_factors_data[idx]
        popup = ctk.CTkToplevel(self)
        popup.title("HRV-Kontext / Besonderheiten")
        popup.geometry("440x560")
        popup.transient(self)
        popup.after(50, popup.grab_set)  # nach Sichtbarwerden modal

        act = self.recent_acts_data[idx]
        ctk.CTkLabel(popup, text=f"Besonderheiten – {act.get('start_date_local','')[:10]}",
                     font=("Roboto", 16, "bold")).pack(anchor="w", padx=20, pady=(16, 2))
        ctk.CTkLabel(popup, text="Nicht-trainingsbedingte Einflüsse auf die HRV, damit die KI einen\nEinbruch korrekt einordnet.",
                     text_color="gray", font=("Roboto", 11), justify="left").pack(anchor="w", padx=20, pady=(0, 10))

        scroll = ctk.CTkScrollableFrame(popup, fg_color="transparent")
        scroll.pack(fill="both", expand=True, padx=16, pady=(0, 8))

        local_vars = {}
        for group, factors in HRV_CONTEXT_FACTORS.items():
            ctk.CTkLabel(scroll, text=group, font=("Roboto", 13, "bold")).pack(anchor="w", pady=(8, 2))
            for key, label in factors:
                v = ctk.BooleanVar(value=key in data["tags"])
                local_vars[key] = v
                ctk.CTkCheckBox(scroll, text=label, variable=v, font=("Roboto", 12)).pack(anchor="w", padx=8, pady=2)

        ctk.CTkLabel(scroll, text="Notiz (optional)", font=("Roboto", 13, "bold")).pack(anchor="w", pady=(10, 2))
        note_box = ctk.CTkTextbox(scroll, height=70)
        note_box.pack(fill="x", padx=2)
        note_box.insert("1.0", data["note"])

        def save_and_close():
            data["tags"] = [k for k, v in local_vars.items() if v.get()]
            data["note"] = note_box.get("1.0", "end").strip()
            self._update_context_badge(idx)
            popup.destroy()

        ctk.CTkButton(popup, text="Speichern", command=save_and_close, height=40).pack(fill="x", padx=16, pady=(0, 16))

    # =========================================================
    # --- SCHNELLABRUF: NACH DEM TRAINING, EIN KLICK ---
    # =========================================================
    def start_quicksync_thread(self):
        if self.is_running: return
        if not self._ensure_export_path_writable(): return
        api_key = self.api_key_var.get().strip()
        if not api_key:
            self.safe_messagebox("Fehler", "Bitte API Key eingeben.", True)
            return
        self.save_config()
        self._begin_task(self.btn_quicksync)
        self.safe_log("--- ⚡ SCHNELLABRUF GESTARTET (neue Einheiten seit dem letzten Export) ---")
        threading.Thread(target=self._run_quicksync_task, args=(api_key,), daemon=True).start()

    def _run_quicksync_task(self, api_key):
        """Ein Klick nach dem Training: neue Einheiten finden, auswerten, ablegen."""
        try:
            self.safe_log("Suche neue Einheiten...")
            session, fetcher, athlete_id = self.get_session_and_id(api_key)

            # Der Trainingsplan kommt zuerst: Er soll auch dann aktuell sein, wenn seit
            # dem letzten Export kein Training dazukam.
            plan_line = self._training_plan_line(session, athlete_id)

            cached = self._load_history_cache()

            oldest_iso = (datetime.now() - timedelta(days=QUICKSYNC_LOOKBACK_DAYS)).strftime("%Y-%m-%dT00:00:00")
            activities = fetcher(f"{API_BASE}/athlete/{athlete_id}/activities",
                                 params={"oldest": oldest_iso})
            candidates = [a for a in (activities or []) if a.get("type") in VALID_ACTIVITY_TYPES]

            new_acts = export_support.select_new_activities(
                candidates, cached, limit=QUICKSYNC_MAX_ACTIVITIES)

            if not new_acts:
                self.safe_progress(1.0)
                self.safe_log("Keine neuen Einheiten – alles bereits exportiert.")
                self.safe_messagebox(
                    "Schnellabruf",
                    "Keine neuen Einheiten gefunden.\n\n"
                    "Seit dem letzten Export ist kein Training dazugekommen.\n\n"
                    f"Trainingsplan:\n{plan_line}")
                return

            self.safe_log(f"{len(new_acts)} neue Einheit(en) gefunden.")

            wellness_map = {}
            if self.include_wellness_var.get():
                self.safe_log("Lade Erholungsdaten...")
                sel_dates = [str(act.get("start_date_local", ""))[:10] for act in new_acts
                             if act.get("start_date_local")]
                if sel_dates:
                    earliest = datetime.strptime(min(sel_dates), "%Y-%m-%d") - timedelta(days=WELLNESS_LEAD_DAYS)
                else:
                    earliest = datetime.now() - timedelta(days=WELLNESS_LEAD_DAYS)
                wellness_map = self.fetch_wellness_map(
                    fetcher, athlete_id, earliest.strftime("%Y-%m-%d"),
                    datetime.now().strftime("%Y-%m-%d"))

            # --- Verarbeitung mit voller Detailtiefe ---
            processed_list = []
            skipped = 0
            for idx, act in enumerate(new_acts):
                if self.cancel_requested:
                    self.safe_log("Abbruch – bereits verarbeitete Einheiten werden gesichert.")
                    break
                self.safe_log(f"[{idx+1}/{len(new_acts)}] Detail-Analyse: {act.get('name')}")
                self.safe_progress(0.1 + 0.7 * ((idx + 1) / len(new_acts)))
                time.sleep(export_support.THROTTLE_SECONDS)

                try:
                    processed_list.append(
                        self._process_single_activity(fetcher, act, wellness_map, do_deep=True))
                except Exception as e:
                    skipped += 1
                    self.safe_log(f"   -> Übersprungen wegen Fehler: {friendly_error(e)}")

            if not processed_list:
                self.safe_progress(1.0)
                self.safe_log("Keine Einheit konnte verarbeitet werden.")
                return

            # --- Bericht aus den VOLLSTÄNDIGEN Objekten ---
            self.safe_log("Schreibe Dossier für NotebookLM...")
            save_path_md = os.path.join(self.path_var.get(), QUICK_MD_DATA_FILE_NAME)
            md_text = analysis.build_quick_markdown(
                processed_list, self._current_profile(), wellness_map,
                history_activities=cached, reference_days=REFERENCE_DAYS)
            with open(save_path_md, "w", encoding="utf-8") as f:
                f.write(md_text)

            wrote_json = self._write_optional_json(processed_list, wellness_map)

            # --- Erst jetzt in den Cache: gekürzte Kopien via upsert ---
            updated_cache = export_support.upsert_cache_activities(cached, processed_list)
            self._save_history_cache(updated_cache)

            self.safe_progress(1.0)
            note = f"\n{skipped} Einheit(en) übersprungen." if skipped else ""
            json_line = f"\n- {QUICK_DATA_FILE_NAME}" if wrote_json else ""
            self.safe_log(f"✓ Schnellabruf fertig: {len(processed_list)} Einheit(en) exportiert.")
            self.safe_messagebox(
                "Schnellabruf erfolgreich",
                f"{len(processed_list)} neue Einheit(en) für NotebookLM exportiert:\n\n"
                f"- {QUICK_MD_DATA_FILE_NAME}{json_line}\n{plan_line}{note}")

        except Exception as e:
            self.safe_log(f"FEHLER IM SCHNELLABRUF: {friendly_error(e)}")
            traceback.print_exc()
        finally:
            self._end_task()

    # =========================================================
    # --- TRAININGSPLAN: GEPLANTE WORKOUTS AUS DEM KALENDER ---
    # =========================================================
    def start_plan_export_thread(self):
        if self.is_running: return
        if not self._ensure_export_path_writable(): return
        api_key = self.api_key_var.get().strip()
        if not api_key:
            self.safe_messagebox("Fehler", "Bitte API Key eingeben.", True)
            return
        self.save_config()
        self._begin_task()
        self.safe_log("--- 📅 TRAININGSPLAN-EXPORT GESTARTET ---")
        threading.Thread(target=self._run_plan_export_task, args=(api_key,), daemon=True).start()

    def _run_plan_export_task(self, api_key):
        """Nur den Trainingsplan holen und ablegen — Fehler werden hier sichtbar gemeldet."""
        try:
            session, _, athlete_id = self.get_session_and_id(api_key)
            self.safe_progress(0.3)
            count, days = self._write_training_plan(session, athlete_id)
            self.safe_progress(1.0)
            self.safe_messagebox(
                "Trainingsplan exportiert",
                f"{count} geplante(s) Workout(s) der nächsten {days} Tage für NotebookLM "
                f"exportiert:\n\n- {PLAN_MD_DATA_FILE_NAME}")
        except Exception as e:
            self.safe_log(f"FEHLER IM TRAININGSPLAN-EXPORT: {friendly_error(e)}")
            self.safe_messagebox("Trainingsplan", f"Export fehlgeschlagen:\n{friendly_error(e)}", True)
        finally:
            self._end_task()

    def _write_training_plan(self, session, athlete_id) -> tuple:
        """Holt die geplanten Workouts und schreibt das Plan-Dossier atomar.

        Gibt (anzahl_workouts, tage) zurück; Fehler werden weitergereicht.
        """
        days = export_support.normalize_plan_days(self.plan_days_var.get())
        md_text, count = export_support.export_training_plan(
            self.api_service, session, athlete_id, self._current_profile(), days,
            log_cb=self.safe_log)

        path = os.path.join(self.path_var.get(), PLAN_MD_DATA_FILE_NAME)
        temp_path = path + ".tmp"
        with open(temp_path, "w", encoding="utf-8") as f:
            f.write(md_text)
        os.replace(temp_path, path)
        self.safe_log(f"Trainingsplan gespeichert: {count} Workout(s), {days} Tage.")
        return count, days

    def _training_plan_line(self, session, athlete_id) -> str:
        """Trainingsplan als Zusatzdatei eines Exports.

        Ein fehlgeschlagener Plan-Abruf kippt den umgebenden Export nicht — die
        absolvierten Einheiten sind wichtiger. Liefert die Zeile für den Erfolgsdialog.
        """
        try:
            count, days = self._write_training_plan(session, athlete_id)
            return f"- {PLAN_MD_DATA_FILE_NAME} ({count} geplante Workouts, {days} Tage)"
        except Exception as e:
            self.safe_log(f"Trainingsplan nicht aktualisiert: {friendly_error(e)}")
            return f"- {PLAN_MD_DATA_FILE_NAME}: nicht aktualisiert ({friendly_error(e)})"

    def start_quick_export_thread(self):
        if self.is_running: return
        if not self._ensure_export_path_writable(): return
        api_key = self.api_key_var.get().strip()
        
        # Sammle ausgewählte Aktivitäten samt Tiefen-Analyse-Flag und HRV-Kontext ein
        selected = []
        for i, var in enumerate(self.checkbox_vars):
            if var.get():
                do_deep = self.deep_checkbox_vars[i].get() if i < len(self.deep_checkbox_vars) else False
                context = self.context_factors_data[i] if i < len(self.context_factors_data) else None
                selected.append((self.recent_acts_data[i], do_deep, context))

        if not selected:
            self.safe_messagebox("Hinweis", "Bitte mindestens eine Einheit anhaken.")
            return

        self.save_config()
        self._begin_task(self.btn_export_quick)
        threading.Thread(target=self._run_quick_export_task, args=(api_key, selected), daemon=True).start()

    def _run_quick_export_task(self, api_key, selected):
        try:
            self.safe_log(f"Starte Detail-Abruf für {len(selected)} Einheit(en)...")
            session, fetcher, athlete_id = self.get_session_and_id(api_key)

            # Gesundheitsdaten-Fenster aus den ausgewählten Einheiten ableiten (nicht fix 45 Tage):
            # frühestes Einheiten-Datum minus ~3 Tage Vorlauf bis heute → kompakter Erholungstrend.
            wellness_map = {}
            if self.include_wellness_var.get():
                sel_dates = [str(act.get("start_date_local", ""))[:10] for act, _, _ in selected
                             if act.get("start_date_local")]
                if sel_dates:
                    earliest = datetime.strptime(min(sel_dates), "%Y-%m-%d") - timedelta(days=WELLNESS_LEAD_DAYS)
                else:
                    earliest = datetime.now() - timedelta(days=WELLNESS_LEAD_DAYS)
                oldest_date = earliest.strftime("%Y-%m-%d")
                newest_date = datetime.now().strftime("%Y-%m-%d")
                wellness_map = self.fetch_wellness_map(fetcher, athlete_id, oldest_date, newest_date)

            processed_activities = []
            for idx, (act, do_deep, context) in enumerate(selected):
                if self.cancel_requested:
                    self.safe_log("Abbruch – speichere die bereits verarbeiteten Einheiten.")
                    break
                act_id = act.get("id")
                self.safe_log(f"[{idx+1}/{len(selected)}] Verarbeite: {act.get('name')}")
                self.safe_progress((idx) / len(selected))
                time.sleep(0.5)

                try:
                    processed = self._process_single_activity(fetcher, act, wellness_map, do_deep, context)
                    processed_activities.append(processed)
                except Exception as e:
                    self.safe_log(f"   -> Fehler bei Einheit {act_id}: {e}")

            if processed_activities:
                # Markdown-Dossier für NotebookLM speichern
                save_path_md = os.path.join(self.path_var.get(), QUICK_MD_DATA_FILE_NAME)
                md_text = analysis.build_quick_markdown(
                    processed_activities, self._current_profile(), wellness_map,
                    history_activities=self._load_history_cache(),
                    reference_days=REFERENCE_DAYS)
                with open(save_path_md, "w", encoding="utf-8") as f:
                    f.write(md_text)

                wrote_json = self._write_optional_json(processed_activities, wellness_map)

                # Cache mit den neu verarbeiteten Einheiten aktualisieren (gekürzte Kopien via upsert)
                cached = self._load_history_cache()
                updated_cache = export_support.upsert_cache_activities(cached, processed_activities)
                self._save_history_cache(updated_cache)

                files = [f"- {QUICK_MD_DATA_FILE_NAME} (für NotebookLM)"]
                if wrote_json:
                    files.append(f"- {QUICK_DATA_FILE_NAME}")
                # Der Trainingsplan wandert bei jedem Quick-Export mit, damit
                # NotebookLM das Soll neben dem frischen Ist sieht.
                files.append(self._training_plan_line(session, athlete_id))
                self.safe_log(f"Quick-Export gespeichert: {', '.join(f[2:] for f in files)}")
                self.safe_messagebox(
                    "Erfolg",
                    f"{len(processed_activities)} Einheit(en) exportiert:\n\n" + "\n".join(files))
            
            self.safe_progress(1)

        except Exception as e:
            self.safe_log(f"FEHLER: {friendly_error(e)}")
            traceback.print_exc()
        finally:
            self._end_task()

    # =========================================================
    # --- BULK EXPORT LOGIK (TAB 2 - LEGACY) ---
    # =========================================================
    def start_bulk_thread(self):
        if self.is_running: return
        if not self._ensure_export_path_writable(): return
        api_key = self.api_key_var.get().strip()
        if not api_key:
            self.safe_messagebox("Fehler", "Bitte API Key eingeben.", True)
            return
        self.save_config()
        self._begin_task(self.btn_start_bulk)
        self.safe_log("--- Bulk-Historien-Abruf gestartet ---")
        threading.Thread(target=self._run_bulk_task, args=(api_key,), daemon=True).start()

    def _run_bulk_task(self, api_key):
        try:
            self.safe_log("Verbinde mit Intervals.icu...")
            _, fetcher, athlete_id = self.get_session_and_id(api_key)

            cache_path = os.path.join(self.path_var.get(), CACHE_FILE_NAME)
            old_path = os.path.join(self.path_var.get(), OLD_DATA_FILE_NAME)
            md_path = os.path.join(self.path_var.get(), MD_DATA_FILE_NAME)

            existing_data = {"activities": []}
            existing_ids = set()
            
            # Lade bestehenden Cache (CACHE_FILE_NAME bevorzugt, Fallback auf altes JSON)
            load_source = cache_path if os.path.exists(cache_path) else (old_path if os.path.exists(old_path) else None)
            if load_source:
                try:
                    with open(load_source, "r", encoding="utf-8") as f:
                        loaded = json.load(f)
                        if isinstance(loaded, dict) and "activities" in loaded:
                            existing_data["activities"] = loaded["activities"]
                            existing_ids = {str(act["id"]) for act in existing_data["activities"] if "id" in act}
                            self.safe_log(f"Cache intakt: {len(existing_ids)} Einheiten geladen.")
                except Exception as e:
                    self.safe_log("Cache unlesbar, starte Neuaufbau.")

            days_map = {"1 Monat": 30, "3 Monate": 90, "6 Monate": 180, "1 Jahr": 365}
            days_back = days_map.get(self.time_range_var.get(), 90)
            oldest_iso = (datetime.now() - timedelta(days=days_back)).strftime("%Y-%m-%dT00:00:00")
            
            activities = fetcher(f"{API_BASE}/athlete/{athlete_id}/activities", params={"oldest": oldest_iso})

            # (activities or []): Bei einer leeren Antwort gab es hier ein TypeError.
            to_process = [act for act in (activities or [])
                          if act.get("type") in VALID_ACTIVITY_TYPES
                          and str(act.get("id")) not in existing_ids]

            self.safe_log(f"{len(to_process)} neue Einheiten zur Bulk-Verarbeitung gefunden.")

            # Gesundheitsdaten für den gesamten Abruf-Zeitraum
            wellness_map = {}
            if self.include_wellness_var.get():
                newest_date = datetime.now().strftime("%Y-%m-%d")
                oldest_date = (datetime.now() - timedelta(days=days_back)).strftime("%Y-%m-%d")
                wellness_map = self.fetch_wellness_map(fetcher, athlete_id, oldest_date, newest_date)

            count_saved = 0
            new_activities = []
            for idx, act in enumerate(to_process):
                if self.cancel_requested:
                    self.safe_log("Abbruch – speichere die bereits verarbeiteten Einheiten.")
                    break
                act_id = act.get("id")
                self.safe_log(f"[{idx+1}/{len(to_process)}] Extrahiere: {act.get('name')}")
                self.safe_progress((idx) / len(to_process) if len(to_process) > 0 else 1)
                time.sleep(0.6)

                try:
                    # "auto": Outdoor-Einheiten automatisch tief analysieren
                    processed = self._process_single_activity(fetcher, act, wellness_map, "auto")
                    new_activities.append(processed)
                    count_saved += 1
                except Exception as e:
                    self.safe_log(f"   -> Fehler bei Aktivität {act_id}: {e}")

            if new_activities:
                existing_data["activities"] = export_support.upsert_cache_activities(
                    existing_data["activities"], new_activities)

            if existing_data["activities"]:
                # Fehlende Bestwerte-Kurven nachziehen, damit die Leistungsentwicklung
                # auch strukturierte Indoor-Workouts erfasst.
                if not self.cancel_requested:
                    filled = self._backfill_power_curves(fetcher, existing_data)
                    if filled:
                        self.safe_log(f"{filled} Bestwerte-Kurven ergänzt.")

                # 1. Inkrementellen Cache schreiben
                temp_cache = cache_path + ".tmp"
                with open(temp_cache, "w", encoding="utf-8") as f:
                    json.dump({"activities": existing_data["activities"]}, f, ensure_ascii=False)
                os.replace(temp_cache, cache_path)

                # 2. Markdown-Export für Google NotebookLM / Gemini generieren
                self.safe_log("Erstelle Markdown-Bericht für NotebookLM...")
                md_text = analysis.build_history_markdown(existing_data["activities"], self._current_profile(), wellness_map)
                
                temp_md = md_path + ".tmp"
                with open(temp_md, "w", encoding="utf-8") as f:
                    f.write(md_text)
                os.replace(temp_md, md_path)

                if count_saved > 0:
                    self.safe_log(f"Markdown-Export erfolgreich gespeichert: {MD_DATA_FILE_NAME}")
                    self.safe_messagebox("Erfolg", f"{count_saved} neue Einheiten synchronisiert.\nMarkdown-Historie für NotebookLM erstellt:\n{MD_DATA_FILE_NAME}")
                else:
                    self.safe_log(f"Markdown-Export aktualisiert: {MD_DATA_FILE_NAME}")
                    self.safe_messagebox("Aktuell", f"Historie ist aktuell ({len(existing_data['activities'])} Einheiten).\nMarkdown-Datei aktualisiert:\n{MD_DATA_FILE_NAME}")
            else:
                self.safe_log("Keine Aktivitäten zum Exportieren vorhanden.")
            
            self.safe_progress(1)

        except Exception as e:
            self.safe_log(f"UNERWARTETER ABBRUCH: {friendly_error(e)}")
            traceback.print_exc()
        finally:
            self._end_task()

    # =========================================================
    # --- GEMEINSAME EXTRAKTIONS-LOGIK (delegiert an intervals_analysis) ---
    # =========================================================
    def _backfill_power_curves(self, fetcher, existing_data: dict) -> int:
        """Zieht fehlende Bestwerte-Kurven nach (identisch zur Android-Version)."""
        return export_support.backfill_power_curves(
            fetch_curve=lambda act_id: self._fetch_power_curve_only(fetcher, act_id),
            cache_data=existing_data,
            should_cancel=lambda: self.cancel_requested,
            status_cb=self.safe_log,
        )

    def _load_history_cache(self) -> list:
        """Lädt die gecachten Einheiten als Bezugsgrösse für den Quick-Export.

        Ohne Referenz ist eine einzelne Kennzahl nicht bewertbar. Fehlt der Cache,
        wird eine leere Liste geliefert — der Einordnungs-Block entfällt dann.
        """
        cache_path = os.path.join(self.path_var.get(), CACHE_FILE_NAME)
        if not os.path.exists(cache_path):
            return []
        try:
            with open(cache_path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict) and isinstance(loaded.get("activities"), list):
                return loaded["activities"]
        except Exception as e:
            self.safe_log(f"Verlauf für die Einordnung nicht lesbar: {e}")
        return []

    def _save_history_cache(self, activities: list) -> None:
        """Schreibt den Historien-Cache atomar zurück.

        Über eine temporäre Datei mit anschliessendem `os.replace`: Bricht der
        Schreibvorgang ab, bleibt der alte Cache heil, statt halb überschrieben
        zurückzubleiben.
        """
        cache_path = os.path.join(self.path_var.get(), CACHE_FILE_NAME)
        temp_path = cache_path + ".tmp"
        with open(temp_path, "w", encoding="utf-8") as f:
            json.dump({"activities": activities}, f, ensure_ascii=False)
        os.replace(temp_path, cache_path)

    def _current_profile(self) -> dict:
        """Tagesaktuelles Profil — derselbe Aufbau wie in der App (`build_profile`).

        Schwellen und Körperwerte stammen vom letzten API-Login; die Eingabefelder
        liefern nur noch die Rückfallwerte für Max HR, Alter und VO2max.
        """
        fallbacks = {"max_hr": self.max_hr_var.get(), "age": self.age_var.get(),
                     "vo2max": self.vo2max_var.get()}
        profile = intervals_api.build_profile(fallbacks, self.sport_thresholds,
                                              self._body_metrics, self._athlete_values)
        profile["export_date"] = datetime.now().isoformat()
        return profile

    def build_final_json(self, activities_list, wellness_map=None, mode="quick"):
        return analysis.build_final_json(activities_list, self._current_profile(), wellness_map, mode=mode)

    def _write_optional_json(self, activities_list, wellness_map=None, mode="quick") -> bool:
        """Schreibt die JSON-Datei nur, wenn sie in den Einstellungen aktiviert ist.

        Für Google NotebookLM und Gemini genügen die Markdown-Dateien; das JSON ist ein
        maschinenlesbares Zusatzformat und daher standardmässig abgeschaltet.
        Gibt zurück, ob geschrieben wurde.
        """
        if not self.export_json_var.get():
            return False

        save_path = os.path.join(self.path_var.get(), QUICK_DATA_FILE_NAME)
        try:
            final_json = self.build_final_json(activities_list, wellness_map, mode=mode)
            with open(save_path, "w", encoding="utf-8") as f:
                json.dump(final_json, f, indent=2, ensure_ascii=False)
            return True
        except Exception as e:
            # Der Markdown-Export ist zu diesem Zeitpunkt bereits geschrieben — ein
            # Fehler beim optionalen Zusatzformat darf ihn nicht entwerten.
            self.safe_log(f"JSON-Datei konnte nicht geschrieben werden: {e}")
            return False

    def extract_metrics(self, basic: dict, details: dict, raw_intervals: list,
                        wellness_for_date: dict = None, deep_analysis: dict = None,
                        context_factors: dict = None, hrv_summary: dict = None) -> dict:
        return analysis.extract_metrics(basic, details, raw_intervals,
                                        wellness_for_date=wellness_for_date,
                                        deep_analysis=deep_analysis,
                                        context_factors=context_factors,
                                        hrv_summary=hrv_summary)

if __name__ == "__main__":
    app = IntervalsFetcherApp()
    app.mainloop()