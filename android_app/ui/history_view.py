"""Historien-Archiv & Bulk-Export im Material-3-Design."""
import os
import sys
import time

import flet as ft

from config import (MD_DATA_FILE_NAME, DETAIL_MD_DATA_FILE_NAME, SPECIAL_MD_DATA_FILE_NAME,
                    COLOR_SURFACE, COLOR_OUTLINE, TEXT_MUTED)
from services.intervals_api import friendly_error
from ui import export_helpers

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

from datetime import datetime, timedelta

RANGE_TO_DAYS = {"1 Monat": 30, "3 Monate": 90, "6 Monate": 180, "1 Jahr": 365}

# Vorbelegung des Spezialexports: ein Zeitraum, der älter ist als das Detailarchiv.
SPECIAL_DEFAULT_FROM_DAYS = 140
SPECIAL_DEFAULT_TO_DAYS = 85


def parse_special_range(first_text, last_text, today=None) -> tuple:
    """Prüft die Eingaben des Spezialexports. Gibt (von, bis) als ISO-Tage zurück."""
    today = today or datetime.now().date()
    values = []
    for label, text in (("Von", first_text), ("Bis", last_text)):
        raw = str(text or "").strip()
        try:
            values.append(datetime.strptime(raw, "%Y-%m-%d").date())
        except ValueError:
            raise ValueError(f"„{label}“ bitte als JJJJ-MM-TT eingeben (z. B. 2026-09-01).")
    first, last = values
    if first > last:
        raise ValueError("„Von“ liegt nach „Bis“.")
    if last > today:
        last = today
    return first.isoformat(), last.isoformat()


class HistoryView(ft.Container):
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
        self.last_history_md = ""
        self.last_special_md = ""

        self._build_ui()
        self.runner.add_listener(self._on_runner_state)

    # =====================================================================
    # Aufbau
    # =====================================================================

    def _build_ui(self):
        self.cache_count_text = ft.Text("", size=11, weight=ft.FontWeight.BOLD, color="#A8C7FA")
        self._update_cache_count(update=False)

        cache_badge = ft.Container(
            content=self.cache_count_text,
            bgcolor="#1F2430",
            padding=ft.Padding(left=8, right=8, top=3, bottom=3),
            border_radius=10,
        )

        header_row = ft.Row(
            [
                ft.Text("📚 Historien-Export", size=16, weight=ft.FontWeight.BOLD),
                cache_badge,
            ],
            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )

        self.range_dropdown = ft.Dropdown(
            options=[ft.dropdown.Option(key=k, text=k) for k in RANGE_TO_DAYS],
            value=self.storage.get("time_range", "3 Monate"),
            expand=True,
            content_padding=ft.Padding(left=10, right=8, top=2, bottom=2),
            border_radius=12,
            text_size=13,
        )

        self.bulk_btn = ft.Button(
            content="Historie synchronisieren",
            icon=ft.Icons.SYNC_ROUNDED,
            on_click=self.on_bulk_clicked,
            height=42,
            width=float("inf"),
            style=ft.ButtonStyle(
                color=ft.Colors.WHITE,
                bgcolor="#1976D2",
                padding=ft.Padding(left=12, right=12, top=0, bottom=0),
                shape=ft.RoundedRectangleBorder(radius=14),
            ),
            expand=True,
        )

        self.clear_cache_btn = ft.Button(
            content="Cache leeren",
            icon=ft.Icons.DELETE_SWEEP_ROUNDED,
            on_click=self.on_clear_cache_clicked,
            height=40,
            style=ft.ButtonStyle(
                color=ft.Colors.RED_300,
                bgcolor=ft.Colors.with_opacity(0.12, ft.Colors.RED_400),
                padding=ft.Padding(left=8, right=8, top=0, bottom=0),
                shape=ft.RoundedRectangleBorder(radius=12),
            ),
            expand=1,
        )

        self.share_btn = ft.Button(
            content="Als Datei speichern",
            icon=ft.Icons.IOS_SHARE_ROUNDED,
            on_click=self.on_share_clicked,
            disabled=True,
            height=40,
            style=ft.ButtonStyle(
                color=ft.Colors.WHITE,
                bgcolor="#00875A",
                padding=ft.Padding(left=8, right=8, top=0, bottom=0),
                shape=ft.RoundedRectangleBorder(radius=12),
            ),
            expand=1,
        )

        today = datetime.now()
        self.special_from_field = ft.TextField(
            label="Von", hint_text="JJJJ-MM-TT", dense=True, expand=True, text_size=13,
            value=(today - timedelta(days=SPECIAL_DEFAULT_FROM_DAYS)).strftime("%Y-%m-%d"))
        self.special_to_field = ft.TextField(
            label="Bis", hint_text="JJJJ-MM-TT", dense=True, expand=True, text_size=13,
            value=(today - timedelta(days=SPECIAL_DEFAULT_TO_DAYS)).strftime("%Y-%m-%d"))
        self.special_btn = ft.Button(
            content="Zeitraum exportieren",
            icon=ft.Icons.DATE_RANGE_ROUNDED,
            on_click=self.on_special_clicked,
            height=40,
            width=float("inf"),
            style=ft.ButtonStyle(
                color="#D0BCFF",
                bgcolor=ft.Colors.with_opacity(0.14, "#D0BCFF"),
                padding=ft.Padding(left=12, right=12, top=0, bottom=0),
                shape=ft.RoundedRectangleBorder(radius=14),
            ),
        )
        special_card = ft.Container(
            content=ft.Column(
                [
                    ft.Text("🔎 Spezialexport", size=14, weight=ft.FontWeight.BOLD),
                    ft.Text(
                        f"Einheiten eines frei gewählten Zeitraums in voller Tiefe, eigene Datei "
                        f"{SPECIAL_MD_DATA_FILE_NAME} (höchstens "
                        f"{export_helpers.SPECIAL_EXPORT_MAX_ACTIVITIES} Einheiten). Die übrigen "
                        f"Dateien bleiben unverändert.",
                        size=12, color=TEXT_MUTED,
                    ),
                    ft.Row([self.special_from_field, self.special_to_field], spacing=8),
                    self.special_btn,
                ],
                spacing=8,
            ),
            bgcolor=COLOR_SURFACE,
            border=ft.Border.all(1, COLOR_OUTLINE),
            border_radius=16,
            padding=14,
        )

        control_card = ft.Container(
            content=ft.Column(
                [
                    ft.Text(
                        f"Erzeugt {MD_DATA_FILE_NAME} mit Monats-Trends, MMP-Bestwerten & "
                        f"Belastungsbilanz sowie {DETAIL_MD_DATA_FILE_NAME} mit den "
                        f"Einzeleinheiten der letzten Wochen.",
                        size=12, color=TEXT_MUTED,
                    ),
                    ft.Row(
                        [ft.Text("Zeitraum:", size=12, color=TEXT_MUTED), self.range_dropdown],
                        spacing=10,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                    self.bulk_btn,
                    ft.Row(
                        [self.share_btn, self.clear_cache_btn],
                        spacing=8,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                ],
                spacing=10,
            ),
            bgcolor=COLOR_SURFACE,
            border=ft.Border.all(1, COLOR_OUTLINE),
            border_radius=16,
            padding=14,
        )

        self.progress_bar = ft.ProgressBar(value=0, visible=False, color="#A8C7FA", height=3)
        self.status_text = ft.Text(
            "Bereit für die Historien-Synchronisierung.",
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

        self.log_list_view = ft.ListView(expand=True, spacing=2, padding=ft.Padding(left=6, right=6, top=4, bottom=4))
        self.log_container = ft.Container(
            content=self.log_list_view,
            bgcolor="#141519",
            border=ft.Border.all(1, COLOR_OUTLINE),
            border_radius=10,
            visible=False,
            expand=True,
        )

        self.spacer = ft.Container(expand=True)

        self.content = ft.Column(
            [
                header_row,
                control_card,
                special_card,
                self.spacer,
                self.log_container,
                self.progress_bar,
                ft.Row(
                    [self.status_text, self.log_toggle_btn],
                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    spacing=8,
                ),
            ],
            spacing=8,
            expand=True,
        )

    def _toggle_log_panel(self, e=None):
        self._log_open = not self._log_open
        self.log_container.visible = self._log_open
        self.spacer.visible = not self._log_open
        self.log_toggle_text.value = "▾ Protokoll" if self._log_open else "▸ Protokoll"
        self._safe_update()

    def _append_log_line(self, text: str):
        stamp = datetime.now().strftime("%H:%M:%S")
        self.log_list_view.controls.append(
            ft.Text(f"{stamp} | {text}", size=10, color=TEXT_MUTED, selectable=True)
        )
        if len(self.log_list_view.controls) > 100:
            self.log_list_view.controls.pop(0)

    def refresh(self):
        """Wird beim Einblenden der View aufgerufen."""
        self.range_dropdown.value = self.storage.get("time_range", "3 Monate")
        self._update_cache_count(update=False)

    def _update_cache_count(self, update: bool = True):
        count = len(self.storage.load_cache().get("activities", []))
        self.cache_count_text.value = f"{count} im Cache"
        if update:
            self._safe_update()

    # =====================================================================
    # Sperr- und Abbruch-Verwaltung
    # =====================================================================

    def _on_runner_state(self, runner):
        owner = str(runner.owner or "")
        self.bulk_btn.disabled = runner.is_running and owner != "history_bulk"
        self.special_btn.disabled = runner.is_running and owner != "history_special"
        self.clear_cache_btn.disabled = runner.is_running

        self._set_cancel_mode(self.bulk_btn, owner == "history_bulk")
        self._set_cancel_mode(self.special_btn, owner == "history_special")
        self._safe_update()

    def _set_cancel_mode(self, button, active: bool):
        if active:
            if not hasattr(button, "_original_state"):
                button._original_state = (button.content, button.icon, button.on_click)
            button.content = "⛔ Abbrechen"
            button.icon = ft.Icons.STOP_CIRCLE_ROUNDED
            button.on_click = lambda e: self.runner.request_cancel()
            button.disabled = False
        elif hasattr(button, "_original_state"):
            button.content, button.icon, button.on_click = button._original_state
            del button._original_state

    def _safe_update(self):
        try:
            self.app_page.update()
        except Exception:
            pass

    def _ui(self, fn):
        try:
            self.app_page.loop.call_soon_threadsafe(fn)
        except Exception as ex:
            debug_log(f"[HistoryView] UI-Update verworfen: {ex}")

    def _update_status(self, progress_val, text):
        def update():
            self.progress_bar.value = progress_val
            self.status_text.value = text
            self._append_log_line(text)
            self.app_page.update()
        self._ui(update)

    # =====================================================================
    # Aktionen
    # =====================================================================

    def on_clear_cache_clicked(self, e):
        if self.storage.clear_cache():
            self._update_cache_count(update=False)
            self.notify("Lokaler Historien-Cache wurde geleert.")
        else:
            self.notify("Kein bestehender Cache vorhanden.")
        self._safe_update()

    def on_bulk_clicked(self, e):
        api_key = str(self.storage.get("api_key", "") or "").strip()
        if not api_key:
            self.notify("Bitte zuerst den Intervals.icu API-Key in den Einstellungen speichern.", is_error=True)
            return

        range_str = self.range_dropdown.value or "3 Monate"
        self.storage.set("time_range", range_str)
        days_back = RANGE_TO_DAYS.get(range_str, 90)

        if not self.runner.try_begin("history_bulk"):
            self.notify("Es läuft bereits ein Abruf. Bitte warten oder abbrechen.", is_error=True)
            return

        self.progress_bar.visible = True
        self.progress_bar.value = None
        self.status_text.value = f"Starte Historien-Abruf für {range_str}..."
        self.app_page.update()

        def wrapper():
            try:
                self._run_bulk_task(api_key, days_back)
            finally:
                self.runner.end()

        self.app_page.run_thread(wrapper)

    def _run_bulk_task(self, api_key, days_back):
        """Historie synchronisieren: fehlende oder unvollständige Einheiten des
        Zeitraums mit voller Tiefenanalyse holen, dann Historie und Detailarchiv
        aus dem Cache bauen.

        Seit 1.5.0 mit voller Tiefe für alle Einheiten (früher "auto": Rollentraining
        blieb ohne Phasen, Efforts und Verlauf) und mit dem Detailarchiv als eigener
        Datei. Die Historie selbst behält Namen und Aufbau.
        """
        try:
            session = self.api.create_session(api_key)
            conf = self.storage.get_all()
            self._update_status(0.1, "Lade tagesaktuelles Profil (Gewicht, FTP)...")
            profile = self.api.build_current_profile(session, conf)
            athlete_id = self.api.get_athlete_profile(session)["athlete_id"]

            self._update_status(0.15, "Lade Aktivitäten-Liste von Intervals.icu...")
            valid_acts = self.api.fetch_activities_since(session, athlete_id, days_back)

            cache_data = self.storage.load_cache()
            to_process = export_helpers.select_backfill_activities(
                valid_acts, cache_data.get("activities", []))

            wellness_map, wellness_error = {}, None
            if conf.get("include_wellness", True):
                self._update_status(0.25, "Lade Gesundheitsdaten...")
                newest = datetime.now().strftime("%Y-%m-%d")
                oldest = (datetime.now() - timedelta(
                    days=days_back + export_helpers.WELLNESS_LEAD_DAYS)).strftime("%Y-%m-%d")
                wellness_map = self.api.fetch_wellness_map(session, athlete_id, oldest, newest)
                wellness_error = getattr(self.api, "wellness_error", None)

            run = export_helpers.process_full_depth(
                self.api, session, to_process, wellness_map, profile, cache_data,
                should_cancel=lambda: self.runner.cancel_requested,
                status_cb=self._update_status, save_cb=self.storage.save_cache,
                progress=(0.3, 0.8), label="Analysiere")

            # Auch nach Abbruch oder Fehler: der erreichte Stand wird gesichert.
            cache_saved = self.storage.save_cache(cache_data)

            # Fehlende Bestwerte-Kurven nachziehen, damit die Leistungsentwicklung
            # auch strukturierte Indoor-Workouts erfasst.
            if not self.runner.cancel_requested:
                filled = export_helpers.backfill_power_curves(
                    self.api, session, cache_data,
                    should_cancel=lambda: self.runner.cancel_requested,
                    status_cb=lambda text: self._update_status(0.82, text),
                    save_cb=self.storage.save_cache)
                if filled:
                    debug_log(f"[HistoryView] {filled} Bestwerte-Kurven ergänzt.")

            self._update_status(0.85, "Erstelle Historie und Detailarchiv...")
            history = cache_data["activities"]
            hist_md = analysis.build_history_markdown(history, profile, wellness_map)
            weeks = export_helpers.normalize_detail_weeks(conf.get("detail_weeks"))
            detail_acts = export_helpers.select_detail_window(history, weeks)
            details_md = analysis.build_detail_markdown(
                detail_acts, profile, wellness_map, history_activities=history,
                reference_days=export_helpers.REFERENCE_DAYS,
                scope_note=f"Letzte {weeks} Wochen aus dem lokalen Verlauf.")
            self.last_history_md = hist_md
            export_helpers.write_export_files([(MD_DATA_FILE_NAME, hist_md),
                                               (DETAIL_MD_DATA_FILE_NAME, details_md)])

            self._update_status(0.92, "Synchronisiere mit Google Drive...")
            uploaded, errors = export_helpers.sync_to_drive(
                self.gdrive, conf, [(MD_DATA_FILE_NAME, hist_md, "text/markdown"),
                                    (DETAIL_MD_DATA_FILE_NAME, details_md, "text/markdown")])

            def on_done():
                count = len(cache_data.get("activities", []))
                self.cache_count_text.value = f"{count} im Cache"
                self.share_btn.disabled = False
                self.progress_bar.visible = False
                self.progress_bar.value = 1.0

                note = f" · Detailarchiv {len(detail_acts)} Einheiten"
                note += export_helpers.sync_summary(uploaded, errors)
                if run["skipped"]:
                    note += f" · {run['skipped']} Einheit(en) übersprungen"
                if run["incomplete"]:
                    note += f" · {run['incomplete']} ohne Sekundendaten (nächster Lauf)"
                if wellness_error:
                    note += " · ohne Erholungsdaten"
                failed = cache_saved is False or run["save_failed"]
                if failed:
                    note += " · Verlauf NICHT gespeichert"
                prefix = "Abgebrochen" if self.runner.cancel_requested else "✓"
                message = f"{prefix} {count} Einheiten synchronisiert{note}"
                self.status_text.value = message
                self._append_log_line(message)
                for line in export_helpers.one_click_details({"wellness_error": wellness_error},
                                                             uploaded, errors):
                    self._append_log_line(line)
                self.notify(message, is_error=bool(errors) or failed)
                self.app_page.update()

            self._ui(on_done)
        except Exception as ex:
            def on_fail():
                self.progress_bar.visible = False
                message = f"Historien-Abruf fehlgeschlagen: {friendly_error(ex)}"
                self.status_text.value = message
                self._append_log_line(message)
                self.notify(message, is_error=True)
                self.app_page.update()
            self._ui(on_fail)

    # =====================================================================
    # Spezialexport (frei gewählter Zeitraum, eigene Datei)
    # =====================================================================

    def on_special_clicked(self, e):
        api_key = str(self.storage.get("api_key", "") or "").strip()
        if not api_key:
            self.notify("Bitte zuerst den Intervals.icu API-Key in den Einstellungen speichern.", is_error=True)
            return
        try:
            first_day, last_day = parse_special_range(self.special_from_field.value,
                                                      self.special_to_field.value)
        except ValueError as ex:
            self.notify(str(ex), is_error=True)
            return

        if not self.runner.try_begin("history_special"):
            self.notify("Es läuft bereits ein Abruf. Bitte warten oder abbrechen.", is_error=True)
            return

        self.progress_bar.visible = True
        self.progress_bar.value = None
        self.status_text.value = f"Spezialexport {first_day} bis {last_day}..."
        self.app_page.update()

        def wrapper():
            try:
                self._run_special_task(api_key, first_day, last_day)
            finally:
                self.runner.end()

        self.app_page.run_thread(wrapper)

    def _run_special_task(self, api_key, first_day, last_day):
        """Einheiten eines Zeitraums frisch mit voller Tiefe in eine eigene Datei.

        Überschreibt nur `gemini_spezial_export.md`; Historie, Quick-Export,
        Detailarchiv und Plan bleiben unberührt. Die geholten Einheiten ergänzen
        nebenbei den Cache (gekürzt), damit spätere Läufe sie nicht erneut holen.
        """
        try:
            session = self.api.create_session(api_key)
            conf = self.storage.get_all()
            self._update_status(0.05, "Lade tagesaktuelles Profil...")
            profile = self.api.build_current_profile(session, conf)
            athlete_id = self.api.get_athlete_profile(session)["athlete_id"]

            self._update_status(0.1, "Lade Aktivitäten des Zeitraums...")
            acts = self.api.fetch_activities_between(session, athlete_id, first_day, last_day)
            acts = export_helpers.select_date_range(acts, first_day, last_day)
            limit = export_helpers.SPECIAL_EXPORT_MAX_ACTIVITIES
            capped = len(acts) > limit
            acts = acts[:limit]
            if not acts:
                self._finish_special(f"Keine Einheiten zwischen {first_day} und {last_day}.", True)
                return
            self._update_status(0.12, f"{len(acts)} Einheiten, voraussichtlich ca. "
                                      f"{len(acts) * 9} KB / {len(acts) * 2300:,} Wörter".replace(",", "."))

            wellness_map, wellness_error = {}, None
            if conf.get("include_wellness", True):
                oldest = (datetime.strptime(first_day, "%Y-%m-%d") - timedelta(
                    days=export_helpers.WELLNESS_LEAD_DAYS)).strftime("%Y-%m-%d")
                wellness_map = self.api.fetch_wellness_map(session, athlete_id, oldest, last_day)
                wellness_error = getattr(self.api, "wellness_error", None)

            cache_data = self.storage.load_cache()
            run = export_helpers.process_full_depth(
                self.api, session, acts, wellness_map, profile, cache_data,
                should_cancel=lambda: self.runner.cancel_requested,
                status_cb=self._update_status, save_cb=self.storage.save_cache,
                progress=(0.15, 0.85), label="Spezialexport", keep_full=True)
            cache_saved = self.storage.save_cache(cache_data)

            if run["cancelled"]:
                self._finish_special("Spezialexport abgebrochen – Datei nicht geändert.", True)
                return
            if not run["full"]:
                self._finish_special("Keine Einheit konnte verarbeitet werden.", True)
                return

            self._update_status(0.88, "Erstelle Spezialexport...")
            scope = f"Spezialexport {first_day} bis {last_day}"
            if capped:
                scope += f" (auf die jüngsten {limit} Einheiten begrenzt)"
            md_text = analysis.build_detail_markdown(
                run["full"], profile, wellness_map,
                history_activities=cache_data.get("activities", []),
                reference_days=export_helpers.REFERENCE_DAYS,
                title="Spezialexport", scope_note=scope)
            export_helpers.write_export_files([(SPECIAL_MD_DATA_FILE_NAME, md_text)])
            self.last_special_md = md_text

            self._update_status(0.92, "Synchronisiere mit Google Drive...")
            uploaded, errors = export_helpers.sync_to_drive(
                self.gdrive, conf, [(SPECIAL_MD_DATA_FILE_NAME, md_text, "text/markdown")])

            note = export_helpers.sync_summary(uploaded, errors)
            if capped:
                note += f" · auf {limit} begrenzt"
            if run["skipped"]:
                note += f" · {run['skipped']} übersprungen"
            if run["incomplete"]:
                note += f" · {run['incomplete']} ohne Sekundendaten"
            if wellness_error:
                note += " · ohne Erholungsdaten"
            if cache_saved is False or run["save_failed"]:
                note += " · Verlauf NICHT gespeichert"
            size_kb = len(md_text.encode("utf-8")) / 1024.0
            self._finish_special(
                f"✓ Spezialexport: {len(run['full'])} Einheiten, {size_kb:.0f} KB{note}",
                bool(errors) or cache_saved is False)
        except Exception as ex:
            self._finish_special(f"Spezialexport fehlgeschlagen: {friendly_error(ex)}", True)

    def _finish_special(self, message, is_error):
        def done():
            self.progress_bar.visible = False
            self.status_text.value = message
            self._append_log_line(message)
            self._update_cache_count(update=False)
            self.notify(message, is_error=is_error)
            self.app_page.update()
        self._ui(done)

    def on_share_clicked(self, e):
        """Speichert die Historie über den System-Dialog an einen erreichbaren Ort."""
        if not self.last_history_md:
            self.notify("Noch keine Historie erstellt.", is_error=True)
            return
        if not self.file_picker:
            self.notify("Speichern-Dialog steht auf dieser Plattform nicht bereit.", is_error=True)
            return

        async def save():
            try:
                await self.file_picker.save_file(
                    dialog_title="Historie speichern",
                    file_name=MD_DATA_FILE_NAME,
                    src_bytes=self.last_history_md.encode("utf-8"),
                )
            except Exception as ex:
                self.notify(f"Speichern fehlgeschlagen: {ex}", is_error=True)

        self.app_page.run_task(save)
