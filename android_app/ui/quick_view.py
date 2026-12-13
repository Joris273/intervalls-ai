"""Quick-Export und Schnellabruf ("Nach dem Training") im Material-3-Design."""
import json
import os
import sys
import time
from datetime import datetime, timedelta

import flet as ft

from config import (QUICK_DATA_FILE_NAME, QUICK_MD_DATA_FILE_NAME, PLAN_MD_DATA_FILE_NAME,
                    MD_DATA_FILE_NAME, DETAIL_MD_DATA_FILE_NAME,
                    COLOR_SURFACE, COLOR_OUTLINE, TEXT_MUTED)
from services.intervals_api import friendly_error
from ui import dialogs, export_helpers
from ui.context_sheet import show_context_bottom_sheet

try:
    import intervals_analysis as analysis
except ImportError:
    APP_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    PARENT_DIR = os.path.abspath(os.path.join(APP_ROOT, ".."))
    for _path in (APP_ROOT, PARENT_DIR):
        if _path not in sys.path:
            sys.path.insert(0, _path)
    import intervals_analysis as analysis

from app_log import debug_log

# Vorlauf der Wellness-Abfrage beim ausgewählten Export. Der Zeitraum dient der
# Baseline-Berechnung (HRV/Ruhe-HF/Schlaf im Verhältnis zum eigenen Normalwert); im
# Dossier erscheinen nur die Tage rund um die exportierten Einheiten.
WELLNESS_LEAD_DAYS = export_helpers.WELLNESS_LEAD_DAYS

# Zeitraum, gegen den eine einzelne Einheit eingeordnet wird.
REFERENCE_DAYS = export_helpers.REFERENCE_DAYS


class QuickView(ft.Container):
    def __init__(self, page: ft.Page, storage, intervals_api, gdrive_sync, notify_cb,
                 task_runner, file_picker=None):
        super().__init__(expand=True)
        self.app_page = page
        self.storage = storage
        self.api = intervals_api
        self.gdrive = gdrive_sync
        self.notify = notify_cb
        self.runner = task_runner
        self.file_picker = file_picker

        self.recent_activities = []
        self.item_states = []
        self.last_exported_markdown = ""
        self.last_exported_name = QUICK_MD_DATA_FILE_NAME

        self._build_ui()
        self.runner.add_listener(self._on_runner_state)

    # =====================================================================
    # Aufbau
    # =====================================================================

    def _build_ui(self):
        # --- Kompakte Kopfzeile + Status-Pills (optimiert für 340+ dp Breite) ---
        self.icu_badge_text = ft.Text("⚪ ICU", size=10, weight=ft.FontWeight.BOLD, color=ft.Colors.WHITE)
        self.icu_badge = ft.Container(
            content=self.icu_badge_text,
            bgcolor="#2A2B32",
            padding=ft.Padding(left=7, right=7, top=2, bottom=2),
            border_radius=10,
        )
        self.drive_badge_text = ft.Text("⚪ Lokal", size=10, weight=ft.FontWeight.BOLD, color=ft.Colors.WHITE)
        self.drive_badge = ft.Container(
            content=self.drive_badge_text,
            bgcolor="#2A2B32",
            padding=ft.Padding(left=7, right=7, top=2, bottom=2),
            border_radius=10,
        )

        header_bar = ft.Row(
            [
                ft.Text("⚡ Quick-Sync", size=16, weight=ft.FontWeight.BOLD),
                ft.Row([self.icu_badge, self.drive_badge], spacing=5),
            ],
            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )

        # --- Zeile 1: 2-Spalten-Grid für Direkt-Sync & Trainingsplan (einzeilig, gleiche Höhe) ---
        self.quicksync_btn = ft.Button(
            content="Nach dem Training",
            icon=ft.Icons.BOLT_ROUNDED,
            tooltip="Letzte 7 Tage voll auswerten, Historie, Detailarchiv und Plan aktualisieren "
                    "und nach Drive laden",
            on_click=self.on_quicksync_clicked,
            height=40,
            style=ft.ButtonStyle(
                color=ft.Colors.WHITE,
                bgcolor="#7C4DFF",
                padding=ft.Padding(left=10, right=10, top=0, bottom=0),
                shape=ft.RoundedRectangleBorder(radius=14),
            ),
            expand=5,
        )

        self.plan_btn = ft.Button(
            content="Trainingsplan",
            icon=ft.Icons.CALENDAR_MONTH_ROUNDED,
            tooltip="Geplante Workouts aus dem Intervals.icu-Kalender für NotebookLM ablegen",
            on_click=self.on_plan_clicked,
            height=40,
            style=ft.ButtonStyle(
                color="#D0BCFF",
                bgcolor=ft.Colors.with_opacity(0.14, "#D0BCFF"),
                padding=ft.Padding(left=10, right=10, top=0, bottom=0),
                shape=ft.RoundedRectangleBorder(radius=14),
            ),
            expand=4,
        )

        top_action_row = ft.Row(
            [self.quicksync_btn, self.plan_btn],
            spacing=8,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )

        # --- Zeile 2: Anzahl + Einheiten laden (2 gleichgewichtete Elemente, kein Umbruch) ---
        self.count_dropdown = ft.Dropdown(
            options=[
                ft.dropdown.Option(key="5", text="Letzte 5"),
                ft.dropdown.Option(key="10", text="Letzte 10"),
                ft.dropdown.Option(key="15", text="Letzte 15"),
            ],
            value=str(self.storage.get("quick_count", "5")),
            content_padding=ft.Padding(left=10, right=6, top=2, bottom=2),
            border_radius=12,
            text_size=13,
            expand=1,
        )

        self.fetch_btn = ft.Button(
            content="Einheiten laden",
            icon=ft.Icons.REFRESH_ROUNDED,
            on_click=self.on_fetch_clicked,
            height=40,
            style=ft.ButtonStyle(
                color=ft.Colors.WHITE,
                bgcolor="#1976D2",
                padding=ft.Padding(left=10, right=10, top=0, bottom=0),
                shape=ft.RoundedRectangleBorder(radius=14),
            ),
            expand=1,
        )

        load_row = ft.Row(
            [self.count_dropdown, self.fetch_btn],
            spacing=8,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )

        # --- Zeile 3: Schlanker Listen-Header + Scrollbare Liste ---
        list_header = ft.Row(
            [
                ft.Text("Absolvierte Einheiten", size=11, weight=ft.FontWeight.W_600, color=TEXT_MUTED),
                ft.Text("Sync · 🔬 Tief · ⚙ Info", size=10, color=TEXT_MUTED),
            ],
            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )

        self.activity_list = ft.ListView(expand=True, spacing=4, padding=ft.Padding(top=2, bottom=2))
        self._show_empty_placeholder(update=False)

        # --- Zeile 4: Auswahl exportieren (volle Breite) + Teilen-IconButton ---
        self.export_btn = ft.Button(
            content="Auswahl exportieren",
            icon=ft.Icons.DRIVE_FOLDER_UPLOAD_ROUNDED,
            disabled=True,
            on_click=self.on_export_clicked,
            height=40,
            style=ft.ButtonStyle(
                color=ft.Colors.WHITE,
                bgcolor="#00875A",
                padding=ft.Padding(left=12, right=12, top=0, bottom=0),
                shape=ft.RoundedRectangleBorder(radius=14),
            ),
            expand=True,
        )

        self.share_btn = ft.IconButton(
            icon=ft.Icons.IOS_SHARE_ROUNDED,
            tooltip="Export als Datei speichern oder teilen",
            on_click=self.on_share_clicked,
            disabled=True,
            icon_color=TEXT_MUTED,
        )

        export_row = ft.Row(
            [self.export_btn, self.share_btn],
            spacing=4,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )

        # --- Zeile 5: 1-Zeilen-Statusleiste + schlanker Protokoll-Chip + einklappbares Protokoll ---
        self.progress_bar = ft.ProgressBar(value=0, visible=False, color="#7DDC97", height=3)
        self.status_text = ft.Text(
            "System bereit.",
            size=11,
            color=TEXT_MUTED,
            selectable=True,
            max_lines=1,
            overflow=ft.TextOverflow.ELLIPSIS,
            expand=True,
        )

        self._log_open = False
        self.log_toggle_text = ft.Text("▸ Protokoll", size=11, color=TEXT_MUTED, weight=ft.FontWeight.W_500)
        self.log_toggle_btn = ft.Container(
            content=self.log_toggle_text,
            on_click=self._toggle_log_panel,
            bgcolor="#1E1F25",
            border=ft.Border.all(1, COLOR_OUTLINE),
            padding=ft.Padding(left=8, right=8, top=3, bottom=3),
            border_radius=8,
            tooltip="Ausführliches Sync-Protokoll ein-/ausblenden",
        )

        self.log_list_view = ft.ListView(height=80, spacing=2, padding=ft.Padding(left=6, right=6, top=4, bottom=4))
        self.log_container = ft.Container(
            content=self.log_list_view,
            bgcolor="#141519",
            border=ft.Border.all(1, COLOR_OUTLINE),
            border_radius=8,
            visible=False,
        )

        bottom_status = ft.Column(
            [
                self.progress_bar,
                ft.Row(
                    [self.status_text, self.log_toggle_btn],
                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    spacing=8,
                ),
                self.log_container,
            ],
            spacing=3,
        )

        self.content = ft.Column(
            [
                header_bar,
                top_action_row,
                load_row,
                list_header,
                ft.Container(
                    content=self.activity_list,
                    bgcolor="#15161B",
                    border=ft.Border.all(1, COLOR_OUTLINE),
                    border_radius=12,
                    padding=ft.Padding(left=4, right=4, top=2, bottom=2),
                    expand=True,
                ),
                export_row,
                bottom_status,
            ],
            expand=True,
            spacing=6,
        )
        self._refresh_badges()

    def _toggle_log_panel(self, e=None):
        self._log_open = not self._log_open
        self.log_container.visible = self._log_open
        self.log_toggle_text.value = "▾ Protokoll" if self._log_open else "▸ Protokoll"
        self._safe_update()

    def _append_log_line(self, text: str):
        stamp = datetime.now().strftime("%H:%M:%S")
        self.log_list_view.controls.append(
            ft.Text(f"{stamp} | {text}", size=10, color=TEXT_MUTED, selectable=True)
        )
        if len(self.log_list_view.controls) > 80:
            self.log_list_view.controls.pop(0)

    def _refresh_badges(self):
        has_key = bool(str(self.storage.get("api_key", "") or "").strip())
        athlete_id = str(self.storage.get("athlete_id", "") or "").strip()
        if athlete_id:
            label = f"🟢 ICU · {athlete_id}" if len(athlete_id) <= 10 else "🟢 ICU"
            self.icu_badge_text.value = label
            self.icu_badge.bgcolor = "#1B5E20"
        elif has_key:
            self.icu_badge_text.value = "🟢 ICU"
            self.icu_badge.bgcolor = "#1B5E20"
        else:
            self.icu_badge_text.value = "🟠 Key fehlt"
            self.icu_badge.bgcolor = "#4E342E"

        drive_enabled = bool(self.storage.get("gdrive_auto_sync", True))
        drive_auth = bool(self.gdrive and self.gdrive.is_authenticated())
        if drive_enabled and drive_auth:
            self.drive_badge_text.value = "🟢 Drive"
            self.drive_badge.bgcolor = "#0D47A1"
        elif drive_auth:
            self.drive_badge_text.value = "⚪ Pause"
            self.drive_badge.bgcolor = "#2A2B32"
        else:
            self.drive_badge_text.value = "⚪ Lokal"
            self.drive_badge.bgcolor = "#2A2B32"

    def refresh(self):
        """Wird beim Einblenden der View aufgerufen."""
        self.count_dropdown.value = str(self.storage.get("quick_count", "5"))
        self._refresh_badges()

    def _show_empty_placeholder(self, update: bool = True):
        self.activity_list.controls = [
            ft.Container(
                content=ft.Column(
                    [
                        ft.Icon(ft.Icons.DIRECTIONS_BIKE_ROUNDED, size=32, color=TEXT_MUTED),
                        ft.Text("Noch keine Trainings geladen", size=13,
                                weight=ft.FontWeight.W_600, color=ft.Colors.WHITE),
                        ft.Text("Tippe oben auf „Einheiten laden“ oder „Nach dem Training“.",
                                size=11, color=TEXT_MUTED, text_align=ft.TextAlign.CENTER),
                    ],
                    horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                    spacing=4,
                ),
                alignment=ft.Alignment(0, 0),
                padding=16,
            )
        ]
        if update:
            self.app_page.update()

    # =====================================================================
    # Sperr- und Abbruch-Verwaltung
    # =====================================================================

    def _on_runner_state(self, runner):
        """Hält die Buttons mit dem app-weiten Laufzustand im Gleichlauf.

        Zuvor sperrte jede View nur ihre eigenen Buttons — Historien-Sync und
        Schnellabruf konnten gleichzeitig laufen und schrieben konkurrierend in
        dieselbe Cache-Datei.
        """
        owner = str(runner.owner or "")
        has_selection = any(s["selected"] for s in self.item_states)

        self.fetch_btn.disabled = runner.is_running
        self.plan_btn.disabled = runner.is_running
        self.quicksync_btn.disabled = runner.is_running and owner != "quick_sync"
        self.export_btn.disabled = (not has_selection) or (runner.is_running and owner != "quick_export")

        # Erst beide Buttons zurücksetzen, dann den tatsächlich laufenden umschalten —
        # sonst bliebe ein zuvor umgeschalteter Button im Abbrechen-Zustand hängen.
        self._set_cancel_mode(self.quicksync_btn, False)
        self._set_cancel_mode(self.export_btn, False)
        if owner == "quick_sync":
            self._set_cancel_mode(self.quicksync_btn, True)
        elif owner == "quick_export":
            self._set_cancel_mode(self.export_btn, True)

        self._safe_update()

    def _set_cancel_mode(self, button, active: bool):
        """Schaltet den laufenden Button auf 'Abbrechen' um und wieder zurück."""
        if active:
            if not hasattr(button, "_original_state"):
                button._original_state = (button.content, button.icon, button.on_click, button.style)
            button.content = "⛔ Abbrechen"
            button.icon = ft.Icons.STOP_CIRCLE_ROUNDED
            button.on_click = lambda e: self.runner.request_cancel()
            button.disabled = False
        elif hasattr(button, "_original_state"):
            button.content, button.icon, button.on_click, button.style = button._original_state
            del button._original_state

    def _safe_update(self):
        try:
            self.app_page.update()
        except Exception:
            pass

    def _ui(self, fn):
        """Führt eine UI-Änderung auf dem Flet-Event-Loop aus."""
        try:
            self.app_page.loop.call_soon_threadsafe(fn)
        except Exception as ex:
            debug_log(f"[QuickView] UI-Update verworfen: {ex}")

    def _update_status(self, progress_val, text):
        def update():
            self.progress_bar.value = progress_val
            self.status_text.value = text
            self._append_log_line(text)
            self.app_page.update()
        self._ui(update)

    def _finish(self, message: str, is_error: bool = False, progress=None):
        def done():
            self.progress_bar.visible = progress is not None
            if progress is not None:
                self.progress_bar.value = progress
            self.status_text.value = message
            self._append_log_line(message)
            self._refresh_badges()
            self.notify(message, is_error=is_error)
            self.app_page.update()
        self._ui(done)

    def _start(self, owner: str, target, *args) -> bool:
        """Beansprucht den Runner und startet den Hintergrund-Task."""
        if not self.runner.try_begin(owner):
            self.notify("Es läuft bereits ein Abruf. Bitte warten oder abbrechen.", is_error=True)
            return False

        self.progress_bar.visible = True
        self.progress_bar.value = None
        self.app_page.update()

        def wrapper():
            try:
                target(*args)
            finally:
                self.runner.end()

        self.app_page.run_thread(wrapper)
        return True

    # =====================================================================
    # Einheiten laden
    # =====================================================================

    def on_fetch_clicked(self, e):
        api_key = str(self.storage.get("api_key", "") or "").strip()
        if not api_key:
            self.notify("Bitte zuerst den Intervals.icu API-Key in den Einstellungen speichern.", is_error=True)
            return

        count = int(self.count_dropdown.value or 5)
        self.storage.set("quick_count", str(count))
        self.status_text.value = f"Lade die letzten {count} Einheiten..."
        self._start("quick_fetch", self._fetch_task, api_key, count)

    def _fetch_task(self, api_key, count):
        try:
            session = self.api.create_session(api_key)
            prof = self.api.get_athlete_profile(session)
            self.storage.set("athlete_id", prof["athlete_id"])

            acts = self.api.fetch_recent_activities(session, prof["athlete_id"], count=count)
            self.recent_activities = acts
            self.item_states = [
                {
                    "selected": True,
                    # Volle Tiefe für alle: Zuvor nur draussen vorbelegt, Rollentraining
                    # lief ohne Phasen, Efforts und Verlauf durch.
                    "deep": True,
                    "context": {"tags": [], "note": ""},
                }
                for act in acts
            ]

            def update_ui():
                self._refresh_badges()
                self._render_activity_cards()
                self.progress_bar.visible = False
                self.export_btn.disabled = len(acts) == 0
                msg = (f"{len(acts)} Einheiten bereit." if acts
                       else "Keine passenden Rad-/Lauf-Einheiten gefunden.")
                self.status_text.value = msg
                self._append_log_line(msg)
                self.app_page.update()

            self._ui(update_ui)
        except Exception as ex:
            self._finish(friendly_error(ex), is_error=True)

    def _render_activity_cards(self):
        self.activity_list.controls.clear()
        if not self.recent_activities:
            self._show_empty_placeholder(update=False)
            return

        cached_acts = (self.storage.load_cache() or {}).get("activities", [])
        cached_ids = {str(a.get("id")) for a in cached_acts if isinstance(a, dict) and a.get("id") is not None}

        for idx, act in enumerate(self.recent_activities):
            is_run = analysis.sport_of(act.get("type")) == "running"
            sport_icon = "🏃" if is_run else "🚴"

            date_str = str(act.get("start_date_local", ""))[:10]
            short_date = f"{date_str[8:10]}.{date_str[5:7]}." if len(date_str) == 10 else date_str
            name = act.get("name", "Unbenannt")
            dur_str = analysis.format_duration(act.get("moving_time") or act.get("elapsed_time"))
            tss_val = analysis.safe_cast(act.get("icu_training_load"), int)
            tss_str = f"TSS {tss_val}" if tss_val is not None else "–"
            is_synced = str(act.get("id")) in cached_ids

            if is_run:
                pace = analysis.speed_to_pace(act.get("average_speed"))
                metric_str = analysis._fmt_pace(pace) if pace else "—"
            else:
                watts = analysis.safe_cast(act.get("icu_weighted_avg_watts") or act.get("icu_average_watts"), int)
                metric_str = f"{watts} W" if watts else "—"

            state = self.item_states[idx]
            tags_cnt = len(state["context"]["tags"])
            has_note = bool(state["context"]["note"].strip())
            has_context = bool(tags_cnt or has_note)
            ctx_label = f"⚙{tags_cnt}" if tags_cnt else ("⚙•" if has_note else "⚙")

            status_pill = ft.Container(
                content=ft.Text("✓ Sync" if is_synced else "Neu", size=10, weight=ft.FontWeight.BOLD,
                                color="#A5D6A7" if is_synced else "#90CAF9"),
                bgcolor="#1B5E20" if is_synced else "#0D47A1",
                padding=ft.Padding(left=5, right=5, top=1, bottom=1),
                border_radius=6,
            )

            deep_badge = ft.Container(
                content=ft.Text("🔬", size=12),
                tooltip="Stream-Tiefenanalyse",
                on_click=lambda e, i=idx: self._toggle_deep(i, not self.item_states[i]["deep"]),
                width=30,
                height=30,
                alignment=ft.Alignment(0, 0),
                border_radius=8,
                bgcolor="#2C2340" if state["deep"] else "#202127",
                border=ft.Border.all(1, "#7C4DFF" if state["deep"] else COLOR_OUTLINE),
            )

            ctx_badge = ft.Container(
                content=ft.Text(
                    ctx_label,
                    size=11,
                    color=ft.Colors.AMBER_300 if has_context else TEXT_MUTED,
                    weight=ft.FontWeight.BOLD if has_context else ft.FontWeight.NORMAL,
                ),
                tooltip="Nicht-trainingsbedingte HRV-Einflüsse erfassen",
                on_click=lambda e, i=idx, n=name, d=date_str: self._open_context_sheet(i, n, d),
                width=32,
                height=30,
                alignment=ft.Alignment(0, 0),
                border_radius=8,
                bgcolor=(ft.Colors.with_opacity(0.18, ft.Colors.AMBER_400) if has_context else "#202127"),
                border=ft.Border.all(1, ft.Colors.AMBER_400 if has_context else COLOR_OUTLINE),
            )

            row_card = ft.Container(
                content=ft.Row(
                    [
                        ft.Checkbox(
                            value=state["selected"],
                            on_change=lambda e, i=idx: self._toggle_select(i, e.control.value),
                        ),
                        ft.Column(
                            [
                                ft.Row(
                                    [
                                        ft.Text(f"{sport_icon} {short_date} · {name}", size=12,
                                                weight=ft.FontWeight.W_600, max_lines=1,
                                                overflow=ft.TextOverflow.ELLIPSIS, expand=True),
                                        status_pill,
                                    ],
                                    spacing=4,
                                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                                ),
                                ft.Text(f"{dur_str} · {metric_str} · {tss_str}",
                                        size=11, color=TEXT_MUTED, max_lines=1,
                                        overflow=ft.TextOverflow.ELLIPSIS),
                            ],
                            spacing=2,
                            expand=True,
                        ),
                        deep_badge,
                        ctx_badge,
                    ],
                    spacing=4,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                bgcolor=COLOR_SURFACE,
                border=ft.Border.all(1, COLOR_OUTLINE),
                border_radius=10,
                padding=ft.Padding(left=2, right=6, top=3, bottom=3),
            )
            self.activity_list.controls.append(row_card)

    def _toggle_select(self, idx, val):
        self.item_states[idx]["selected"] = val
        self.export_btn.disabled = not any(s["selected"] for s in self.item_states)
        self._safe_update()

    def _toggle_deep(self, idx, val):
        self.item_states[idx]["deep"] = val
        self._render_activity_cards()
        self._safe_update()

    def _open_context_sheet(self, idx, act_name, act_date):
        def on_saved(new_ctx):
            self.item_states[idx]["context"] = new_ctx
            self._render_activity_cards()
            self.app_page.update()

        show_context_bottom_sheet(self.app_page, act_name=act_name, act_date=act_date,
                                  current_data=self.item_states[idx]["context"], on_save_cb=on_saved)

    # =====================================================================
    # Quick-Export
    # =====================================================================

    def on_export_clicked(self, e):
        api_key = str(self.storage.get("api_key", "") or "").strip()
        selected = [
            (act, self.item_states[i]["deep"], self.item_states[i]["context"])
            for i, act in enumerate(self.recent_activities)
            if self.item_states[i]["selected"]
        ]
        if not selected:
            self.notify("Bitte mindestens eine Einheit auswählen.", is_error=True)
            return

        self._start("quick_export", self._export_task, api_key, selected)

    def _export_task(self, api_key, selected):
        try:
            session = self.api.create_session(api_key)
            conf = self.storage.get_all()
            self._update_status(0.05, "Lade tagesaktuelles Profil (Gewicht, FTP)...")
            profile = self.api.build_current_profile(session, conf)
            athlete_id = self.storage.get("athlete_id") or "0"

            wellness_map = {}
            if conf.get("include_wellness", True):
                self._update_status(0.1, "Lade Garmin-/Wellness-Daten...")
                dates = [str(act.get("start_date_local", ""))[:10] for act, _, _ in selected
                         if act.get("start_date_local")]
                if dates:
                    oldest = (datetime.strptime(min(dates), "%Y-%m-%d")
                              - timedelta(days=WELLNESS_LEAD_DAYS)).strftime("%Y-%m-%d")
                    wellness_map = self.api.fetch_wellness_map(session, athlete_id, oldest, max(dates))

            processed_list, skipped = [], 0
            for idx, (act, do_deep, context) in enumerate(selected):
                if self.runner.cancel_requested:
                    break
                self._update_status(0.2 + 0.6 * ((idx + 1) / len(selected)),
                                    f"[{idx + 1}/{len(selected)}] Verarbeite {act.get('name')}...")
                try:
                    processed_list.append(
                        self.api.process_single_activity(session, act, wellness_map, do_deep, context, profile))
                except Exception as ex:
                    # Eine einzelne fehlerhafte Einheit darf den Export nicht kippen.
                    skipped += 1
                    debug_log(f"[QuickView] Einheit {act.get('id')} übersprungen: {ex}")
                time.sleep(export_helpers.THROTTLE_SECONDS)

            if not processed_list:
                self._finish("Keine Einheit konnte verarbeitet werden.", is_error=True)
                return

            self._update_status(0.85, "Erstelle Markdown für NotebookLM...")
            # Der Historien-Cache dient als Bezugsgrösse: Ohne ihn stünden die
            # Kennzahlen ohne Vergleich da und wären für eine KI nicht bewertbar.
            history = self.storage.load_cache().get("activities", [])
            md_text = analysis.build_quick_markdown(processed_list, profile, wellness_map,
                                                    history_activities=history,
                                                    reference_days=REFERENCE_DAYS)
            self.last_exported_markdown = md_text
            self.last_exported_name = QUICK_MD_DATA_FILE_NAME

            files = [(QUICK_MD_DATA_FILE_NAME, md_text)]
            drive_files = [(QUICK_MD_DATA_FILE_NAME, md_text, "text/markdown")]

            # Die JSON-Datei ist ein optionales Zusatzformat; für NotebookLM genügt
            # das Markdown. Sie wird nur auf ausdrücklichen Wunsch erzeugt.
            if conf.get("export_json", False):
                json_text = json.dumps(
                    analysis.build_final_json(processed_list, profile, wellness_map, mode="quick"),
                    indent=2, ensure_ascii=False)
                files.append((QUICK_DATA_FILE_NAME, json_text))
                drive_files.append((QUICK_DATA_FILE_NAME, json_text, "application/json"))

            # Der Trainingsplan wandert bei jedem Quick-Export mit, damit NotebookLM
            # das Soll neben dem frischen Ist sieht.
            self._update_status(0.88, "Lade Trainingsplan...")
            plan_files, plan_drive, plan_note = self._training_plan_files(
                session, athlete_id, profile, conf)
            files += plan_files
            drive_files += plan_drive

            export_helpers.write_export_files(files)

            # Cache mit den neu verarbeiteten Einheiten aktualisieren (gekürzte Kopien)
            cache_data = self.storage.load_cache()
            cache_data["activities"] = export_helpers.upsert_cache_activities(
                cache_data.get("activities", []), processed_list)
            cache_saved = self.storage.save_cache(cache_data)

            self._update_status(0.92, "Synchronisiere mit Google Drive...")
            uploaded, errors = export_helpers.sync_to_drive(self.gdrive, conf, drive_files)
            wellness_error = getattr(self.api, "wellness_error", None)

            def on_done():
                self.share_btn.disabled = False
                self.progress_bar.value = 1.0

                note = plan_note + export_helpers.sync_summary(uploaded, errors)
                if skipped:
                    note += f" · {skipped} Einheit(en) übersprungen"
                if self.runner.cancel_requested:
                    note += " · abgebrochen"
                if wellness_error:
                    note += " · ohne Erholungsdaten"
                if cache_saved is False:
                    note += " · Verlauf nicht gespeichert"

                message = f"✓ Export fertig ({len(processed_list)} Einheiten){note}"
                self.status_text.value = message
                self._append_log_line(message)
                self._refresh_badges()
                if self.recent_activities:
                    self._render_activity_cards()
                self.notify(message, is_error=bool(errors) or cache_saved is False)
                self.app_page.update()

            self._ui(on_done)
        except Exception as ex:
            self._finish(f"Export fehlgeschlagen: {friendly_error(ex)}", is_error=True)

    # =====================================================================
    # Schnellabruf ("Nach dem Training")
    # =====================================================================

    def on_quicksync_clicked(self, e):
        api_key = str(self.storage.get("api_key", "") or "").strip()
        if not api_key:
            self.notify("Bitte zuerst den Intervals.icu API-Key in den Einstellungen speichern.", is_error=True)
            return

        self.status_text.value = "Hole die letzten 7 Tage und aktualisiere die Historie..."
        self._start("quick_sync", self._run_quicksync_task, api_key)

    def _run_quicksync_task(self, api_key):
        """Ein Tipp nach dem Training: die letzte Woche plus Historie, entscheidungsfrei.

        Seit 1.5.0 (Audit 12/2026):

        - **Quick-Export = alle Einheiten der letzten 7 Kalendertage**, jedes Mal
          frisch mit voller Tiefenanalyse (`do_deep=True`). Ein zweiter Klick
          liefert dasselbe, nachgetragene Notizen kommen mit, ein gescheiterter
          Upload heilt beim nächsten Klick.
        - **Historie und Detailarchiv** werden im selben Lauf aus dem Cache gebaut
          und hochgeladen. Ältere Einheiten, die im Cache fehlen oder ohne
          Tiefenanalyse liegen, holt ein abbrechbarer Nachlauf nach.
        - Der Bericht entsteht aus den vollständigen Objekten (mit Zeitreihe); im
          Cache landen gekürzte Kopien. Die Abfolge steckt in
          `export_support.run_one_click`.
        - Keine Einheit in 7 Tagen: Die Quick-Datei bleibt unverändert, Historie,
          Detailarchiv und Plan werden trotzdem aktualisiert.
        """
        try:
            session = self.api.create_session(api_key)
            conf = self.storage.get_all()
            profile = self.api.build_current_profile(session, conf)
            athlete_id = self.api.get_athlete_profile(session)["athlete_id"]

            # Der Trainingsplan kommt zuerst: Er ändert sich unabhängig vom Training
            # und soll auch aktuell sein, wenn in der Woche nichts dazukam.
            self._update_status(0.05, "Lade Trainingsplan...")
            plan_files, plan_drive, plan_note = self._training_plan_files(
                session, athlete_id, profile, conf)

            cache_data = self.storage.load_cache()
            run = export_helpers.run_one_click(
                self.api, session, athlete_id, profile, cache_data,
                include_wellness=conf.get("include_wellness", True),
                detail_weeks=conf.get("detail_weeks"),
                should_cancel=lambda: self.runner.cancel_requested,
                status_cb=self._update_status,
                save_cb=self.storage.save_cache)

            files, drive_files = [], []
            if run["quick_md"]:
                files.append((QUICK_MD_DATA_FILE_NAME, run["quick_md"]))
                drive_files.append((QUICK_MD_DATA_FILE_NAME, run["quick_md"], "text/markdown"))
                # Optionales Zusatzformat wie bisher, standardmässig aus.
                if conf.get("export_json", False):
                    json_text = json.dumps(
                        analysis.build_final_json(run["quick_activities"], profile,
                                                  run["wellness_map"], mode="quick"),
                        indent=2, ensure_ascii=False)
                    files.append((QUICK_DATA_FILE_NAME, json_text))
                    drive_files.append((QUICK_DATA_FILE_NAME, json_text, "application/json"))
            for name, text in ((MD_DATA_FILE_NAME, run["history_md"]),
                               (DETAIL_MD_DATA_FILE_NAME, run["details_md"])):
                if text:
                    files.append((name, text))
                    drive_files.append((name, text, "text/markdown"))
            files += plan_files
            drive_files += plan_drive
            export_helpers.write_export_files(files)

            if run["quick_md"]:
                self.last_exported_markdown = run["quick_md"]
                self.last_exported_name = QUICK_MD_DATA_FILE_NAME

            self._update_status(0.92, "Synchronisiere mit Google Drive...")
            uploaded, errors = export_helpers.sync_to_drive(
                self.gdrive, conf, drive_files, log_cb=lambda t: self._update_status(0.95, t))

            def on_done():
                self.share_btn.disabled = not self.last_exported_markdown
                self.progress_bar.value = 1.0
                message, is_error = export_helpers.one_click_summary(
                    run, uploaded, errors, plan_note)
                self.status_text.value = message
                self._append_log_line(message)
                for line in export_helpers.one_click_details(run, uploaded, errors):
                    self._append_log_line(line)
                self._refresh_badges()
                if self.recent_activities:
                    self._render_activity_cards()
                self.notify(message, is_error=is_error)
                self.app_page.update()

            self._ui(on_done)
        except Exception as ex:
            self._finish(f"Schnellabruf fehlgeschlagen: {friendly_error(ex)}", is_error=True)

    # =====================================================================
    # Trainingsplan (geplante Workouts aus dem Kalender)
    # =====================================================================

    def _training_plan_files(self, session, athlete_id, profile, conf):
        """Plan-Dossier als Zusatzdatei eines Exports.

        Ein fehlgeschlagener Plan-Abruf kippt den umgebenden Export nicht — die
        absolvierten Einheiten sind wichtiger. Gibt (files, drive_files, hinweis) zurück.
        """
        try:
            md_text, count, days = export_helpers.export_training_plan(
                self.api, session, athlete_id, profile, conf)
        except Exception as ex:
            debug_log(f"[QuickView] Trainingsplan übersprungen: {ex}")
            return [], [], f" · Trainingsplan nicht aktualisiert ({friendly_error(ex)})"
        return ([(PLAN_MD_DATA_FILE_NAME, md_text)],
                [(PLAN_MD_DATA_FILE_NAME, md_text, "text/markdown")],
                f" · Trainingsplan: {count} Workout(s), {days} Tage")

    def _finish_plan_only(self, plan_files, plan_drive, plan_note, conf, headline: str):
        """Schliesst einen Lauf ab, in dem nur der Trainingsplan neu ist."""
        uploaded, errors = [], []
        if plan_files:
            export_helpers.write_export_files(plan_files)
            self._update_status(0.92, "Synchronisiere mit Google Drive...")
            uploaded, errors = export_helpers.sync_to_drive(self.gdrive, conf, plan_drive)
            self.last_exported_name, self.last_exported_markdown = plan_files[0]

        def done():
            self.progress_bar.value = 1.0
            if plan_files:
                self.share_btn.disabled = False
            message = f"{headline}{plan_note}{export_helpers.sync_summary(uploaded, errors)}"
            self.status_text.value = message
            self.notify(message, is_error=bool(errors) or not plan_files)
            self.app_page.update()

        self._ui(done)

    def on_plan_clicked(self, e):
        api_key = str(self.storage.get("api_key", "") or "").strip()
        if not api_key:
            self.notify("Bitte zuerst den Intervals.icu API-Key in den Einstellungen speichern.", is_error=True)
            return

        self.status_text.value = "Lade Trainingsplan..."
        self._start("plan_export", self._plan_export_task, api_key)

    def _plan_export_task(self, api_key):
        """Nur den Trainingsplan holen und ablegen — ohne abgeschlossene Einheiten."""
        try:
            session = self.api.create_session(api_key)
            conf = self.storage.get_all()
            profile = self.api.build_current_profile(session, conf)
            prof_info = self.api.get_athlete_profile(session)

            self._update_status(0.3, "Lade geplante Workouts aus dem Kalender...")
            # Hier soll ein Fehler sichtbar werden, statt als Randnotiz zu enden.
            md_text, count, days = export_helpers.export_training_plan(
                self.api, session, prof_info["athlete_id"], profile, conf)

            plan_files = [(PLAN_MD_DATA_FILE_NAME, md_text)]
            plan_drive = [(PLAN_MD_DATA_FILE_NAME, md_text, "text/markdown")]
            self._finish_plan_only(plan_files, plan_drive, "", conf,
                                   f"✓ Trainingsplan exportiert ({count} Workout(s), {days} Tage)")
        except Exception as ex:
            self._finish(f"Trainingsplan fehlgeschlagen: {friendly_error(ex)}", is_error=True)

    # =====================================================================
    # Teilen & Speichern
    # =====================================================================

    def on_share_clicked(self, e):
        """Öffnet den System-Dialog zum Speichern/Teilen der Export-Datei.

        Ohne diesen Weg lagen die Exporte in einem App-privaten Verzeichnis, an das
        die Nutzerin auf dem Smartphone nicht herankommt.
        """
        if not self.last_exported_markdown:
            self.notify("Noch kein Export erstellt.", is_error=True)
            return
        if not self.file_picker:
            self.notify("Speichern-Dialog steht auf dieser Plattform nicht bereit.", is_error=True)
            return

        async def save():
            try:
                await self.file_picker.save_file(
                    dialog_title="Export speichern",
                    file_name=self.last_exported_name,
                    src_bytes=self.last_exported_markdown.encode("utf-8"),
                )
            except Exception as ex:
                self.notify(f"Speichern fehlgeschlagen: {ex}", is_error=True)

        self.app_page.run_task(save)
