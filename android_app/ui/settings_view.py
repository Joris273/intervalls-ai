"""Einstellungen & Profilverwaltung im Material-3-Design."""
import os
import sys

import flet as ft

from config import (GDRIVE_DEFAULT_FOLDER_NAME, COLOR_SURFACE, COLOR_OUTLINE, TEXT_MUTED)
from services.intervals_api import friendly_error
from ui import dialogs, export_helpers
from ui.export_helpers import PLAN_DAYS_OPTIONS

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


class SettingsView(ft.Container):
    def __init__(self, page: ft.Page, storage, intervals_api, gdrive_sync, notify_cb,
                 task_runner=None, on_drive_state_changed=None, file_picker=None):
        super().__init__(expand=True)
        self.app_page = page
        self.storage = storage
        self.api = intervals_api
        self.gdrive = gdrive_sync
        self.notify = notify_cb
        self.runner = task_runner
        self.on_drive_state_changed = on_drive_state_changed
        self.file_picker = file_picker

        self._build_ui()

    # =====================================================================
    # Aufbau
    # =====================================================================

    def _build_ui(self):
        conf = self.storage.get_all()

        # --- Intervals.icu Zugang ---
        self.api_key_field = ft.TextField(
            label="API Key",
            value=conf.get("api_key", ""),
            password=True,
            can_reveal_password=True,
            expand=True,
            text_size=13,
            border_radius=12,
            hint_text="Dein persönlicher Intervals.icu API Key",
        )

        self.athlete_text = ft.Text("", size=12, color=TEXT_MUTED, selectable=True, no_wrap=False)
        self.athlete_id_box = ft.Container(
            content=self.athlete_text,
            bgcolor="#25262E",
            padding=ft.Padding(left=10, right=10, top=8, bottom=8),
            border_radius=10,
            expand=True,
        )

        self.test_api_btn = ft.Button(
            content="Profil laden",
            icon=ft.Icons.VPN_KEY_ROUNDED,
            on_click=self.on_test_api_clicked,
            style=ft.ButtonStyle(
                color=ft.Colors.WHITE,
                bgcolor="#1976D2",
                padding=ft.Padding(left=14, right=14, top=10, bottom=10),
                shape=ft.RoundedRectangleBorder(radius=16),
            ),
        )

        api_card = self._card(
            ft.Icons.KEY_ROUNDED, "#A8C7FA", "Intervals.icu Zugang",
            [
                self.api_key_field,
                ft.Row([self.athlete_id_box, self.test_api_btn], spacing=10,
                       vertical_alignment=ft.CrossAxisAlignment.CENTER),
            ],
        )

        # --- Profil ---
        # Gewicht, FTP (draussen/drinnen) und Lauf-Schwellen kommen bei jedem Export
        # tagesaktuell aus Intervals.icu. Die drei Felder hier sind nur ein Rückfall,
        # falls Intervals.icu keinen Wert hat.
        self.max_hr_field = self._number_field("Max HR", conf.get("max_hr", ""))
        self.age_field = self._number_field("Alter", conf.get("age", ""))
        self.vo2max_field = self._number_field("VO2max", conf.get("vo2max", ""))
        self.profile_summary = ft.Text(
            "Gewicht, FTP draussen/drinnen, Lauf-Schwellen, VO2max, Max HR und Alter werden "
            "bei jedem Export aktuell aus Intervals.icu geholt. „Profil laden\" zeigt den Stand.",
            size=12, color=TEXT_MUTED)

        self.wellness_switch = ft.Switch(value=conf.get("include_wellness", True))
        self.export_json_switch = ft.Switch(value=conf.get("export_json", False))
        self.plan_days_dropdown = ft.Dropdown(
            options=[ft.dropdown.Option(key=str(d), text=f"{d} Tage") for d in PLAN_DAYS_OPTIONS],
            value=self._plan_days_value(conf),
            width=120,
            content_padding=ft.Padding(left=10, right=8, top=4, bottom=4),
            border_radius=12,
            text_size=13,
        )
        self.detail_weeks_dropdown = ft.Dropdown(
            options=[ft.dropdown.Option(key=str(w), text=f"{w} Wochen")
                     for w in export_helpers.DETAIL_WEEKS_OPTIONS],
            value=self._detail_weeks_value(conf),
            width=120,
            content_padding=ft.Padding(left=10, right=8, top=4, bottom=4),
            border_radius=12,
            text_size=13,
        )

        self._profile_panel_open = False
        self.profile_toggle_text = ft.Text(
            "▸ Profil-Rückfallwerte (Max HR, Alter, VO2max)",
            size=12,
            color=TEXT_MUTED,
            weight=ft.FontWeight.W_500,
        )
        self.profile_toggle_btn = ft.Container(
            content=self.profile_toggle_text,
            on_click=self._toggle_profile_panel,
            bgcolor="#25262E",
            border=ft.Border.all(1, COLOR_OUTLINE),
            padding=ft.Padding(left=12, right=12, top=10, bottom=10),
            border_radius=10,
            width=float("inf"),
        )
        self.profile_fallback_box = ft.Container(
            content=ft.Column(
                [
                    self.profile_summary,
                    ft.Text("Nur falls Intervals.icu keinen Wert liefert:", size=11, color=TEXT_MUTED),
                    ft.Row([self.max_hr_field, self.vo2max_field, self.age_field], spacing=8),
                ],
                spacing=6,
            ),
            visible=False,
        )

        profiles_card = ft.Container(
            content=ft.Column(
                [
                    self._card_header(ft.Icons.TUNE_ROUNDED, "#7DDC97", "Export-Optionen & Profil"),
                    self._switch_tile(
                        "❤️ Garmin- & Wellness-Daten",
                        "Schlaf, HRV & Ruhe-HF in die Analyse einbeziehen",
                        self.wellness_switch,
                    ),
                    ft.Divider(height=6, color=COLOR_OUTLINE),
                    self._switch_tile(
                        "📄 Zusätzliche JSON-Datei",
                        "Optionales Rohformat neben den Markdown-Dateien",
                        self.export_json_switch,
                    ),
                    ft.Divider(height=6, color=COLOR_OUTLINE),
                    self._switch_tile(
                        "📅 Trainingsplan-Zeitraum",
                        "Vorschau geplanter Workouts (ab heute)",
                        self.plan_days_dropdown,
                    ),
                    self._switch_tile(
                        "🗂 Detailarchiv",
                        "Einzeleinheiten in gemini_training_details.md (12 Wochen ≈ 0,6 MB)",
                        self.detail_weeks_dropdown,
                    ),
                    ft.Divider(height=6, color=COLOR_OUTLINE),
                    self.profile_toggle_btn,
                    self.profile_fallback_box,
                ],
                spacing=8,
            ),
            bgcolor=COLOR_SURFACE,
            border=ft.Border.all(1, COLOR_OUTLINE),
            border_radius=16,
            padding=14,
        )

        # --- Google Drive ---
        self.gdrive_status_icon = ft.Icon(ft.Icons.RADIO_BUTTON_UNCHECKED_ROUNDED, size=18)
        self.gdrive_status_text = ft.Text("", size=12, weight=ft.FontWeight.W_500, expand=True)

        self.gdrive_folder_field = ft.TextField(
            label="Drive Ordnername",
            value=conf.get("gdrive_folder_name", GDRIVE_DEFAULT_FOLDER_NAME),
            text_size=13,
            border_radius=10,
            hint_text="z.B. NotebookLM_Intervals",
        )

        self.gdrive_folder_id_field = ft.TextField(
            label="Drive Ordner-ID (optional)",
            value=conf.get("gdrive_folder_id", ""),
            text_size=13,
            border_radius=10,
            hint_text="Optional: direkte Google-Drive-Ordner-ID",
        )

        self.gdrive_auto_sync_switch = ft.Switch(value=conf.get("gdrive_auto_sync", True))

        self.gdrive_connect_btn = ft.Button(
            content="Google-Konto",
            icon=ft.Icons.CLOUD_SYNC_ROUNDED,
            on_click=self.on_gdrive_connect_clicked,
            height=40,
            style=ft.ButtonStyle(
                color=ft.Colors.WHITE,
                bgcolor="#0D47A1",
                padding=ft.Padding(left=8, right=8, top=0, bottom=0),
                shape=ft.RoundedRectangleBorder(radius=12),
            ),
            expand=True,
        )

        self.credentials_btn = ft.OutlinedButton(
            "OAuth-Daten",
            icon=ft.Icons.UPLOAD_FILE_ROUNDED,
            on_click=self.on_credentials_clicked,
            height=40,
            style=ft.ButtonStyle(
                color="#A8C7FA",
                padding=ft.Padding(left=8, right=8, top=0, bottom=0),
                shape=ft.RoundedRectangleBorder(radius=12),
            ),
            expand=True,
        )

        gdrive_card = self._card(
            ft.Icons.CLOUD_DONE_ROUNDED, "#FFE082", "Google Drive & NotebookLM",
            [
                ft.Row([self.gdrive_status_icon, self.gdrive_status_text], spacing=6,
                       vertical_alignment=ft.CrossAxisAlignment.CENTER),
                self.gdrive_folder_field,
                self.gdrive_folder_id_field,
                self._switch_tile(
                    "Automatischer Drive-Sync",
                    "Exporte nach jedem Lauf automatisch in Drive aktualisieren",
                    self.gdrive_auto_sync_switch,
                ),
                ft.Row([self.credentials_btn, self.gdrive_connect_btn], spacing=8),
            ],
        )

        self.save_btn = ft.Button(
            content="Einstellungen speichern",
            icon=ft.Icons.SAVE_ROUNDED,
            on_click=self.on_save_clicked,
            style=ft.ButtonStyle(
                color=ft.Colors.WHITE,
                bgcolor="#00875A",
                padding=ft.Padding(left=20, right=20, top=14, bottom=14),
                shape=ft.RoundedRectangleBorder(radius=24),
            ),
            expand=True,
            width=float("inf"),
        )

        self.content = ft.Column(
            [api_card, profiles_card, gdrive_card, ft.Container(height=4),
             self.save_btn, ft.Container(height=16)],
            spacing=12,
            scroll=ft.ScrollMode.AUTO,
        )

        self._apply_athlete_label(conf.get("athlete_name", ""), conf.get("athlete_id", ""))
        self._apply_drive_status()

    # --- kleine Bausteine ---

    def _number_field(self, label, value, hint=None):
        return ft.TextField(label=label, value=str(value or ""), text_size=13, border_radius=10,
                            hint_text=hint, expand=1,
                            keyboard_type=ft.KeyboardType.NUMBER if hint != "m:ss/km" else ft.KeyboardType.TEXT)

    def _card_header(self, icon, color, title):
        return ft.Row(
            [
                ft.Container(content=ft.Icon(icon, color=color, size=22),
                             bgcolor=ft.Colors.with_opacity(0.15, color), padding=6, border_radius=10),
                ft.Text(title, size=15, weight=ft.FontWeight.BOLD),
            ],
            spacing=10,
        )

    def _card(self, icon, color, title, controls):
        return ft.Container(
            content=ft.Column([self._card_header(icon, color, title)] + controls, spacing=12),
            bgcolor=COLOR_SURFACE,
            border=ft.Border.all(1, COLOR_OUTLINE),
            border_radius=18,
            padding=16,
        )

    @staticmethod
    def _plan_days_value(conf) -> str:
        return str(export_helpers.normalize_plan_days(conf.get("plan_days_ahead")))

    @staticmethod
    def _detail_weeks_value(conf) -> str:
        return str(export_helpers.normalize_detail_weeks(conf.get("detail_weeks")))

    def _switch_tile(self, title, subtitle, switch):
        return ft.Row(
            [
                ft.Column(
                    [
                        ft.Text(title, size=14, weight=ft.FontWeight.W_600),
                        ft.Text(subtitle, size=12, color=TEXT_MUTED),
                    ],
                    spacing=2,
                    expand=True,
                ),
                switch,
            ],
            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )

    # =====================================================================
    # Statusanzeige
    # =====================================================================

    def refresh(self):
        """Liest die Konfiguration neu ein, wenn die View eingeblendet wird.

        Ohne diesen Schritt zeigten die Einstellungen dauerhaft den Stand vom
        App-Start, obwohl Quick-Export und Historie zwischenzeitlich Athleten-ID
        und Einheitenzahl geschrieben hatten.

        Ungespeicherte Eingaben bleiben dabei stehen: Ein Feld wird nur
        überschrieben, wenn es noch den zuletzt angezeigten Wert trägt. Zuvor
        gingen Eingaben beim Wechsel des Reiters verloren.
        """
        conf = self.storage.get_all()
        shown = getattr(self, "_shown_values", None)
        if shown is None:
            shown = {}
            self._shown_values = shown
        for field, stored in self._field_values(conf):
            key = id(field)
            if field.value == shown.get(key, field.value):
                field.value = stored
                shown[key] = stored

        self._apply_athlete_label(conf.get("athlete_name", ""), conf.get("athlete_id", ""))
        self._apply_drive_status()

    def _field_values(self, conf: dict) -> list:
        """Eingabefelder mit ihrem gespeicherten Wert."""
        return [
            (self.api_key_field, conf.get("api_key", "")),
            (self.max_hr_field, str(conf.get("max_hr", "") or "")),
            (self.age_field, str(conf.get("age", "") or "")),
            (self.vo2max_field, str(conf.get("vo2max", "") or "")),
            (self.wellness_switch, conf.get("include_wellness", True)),
            (self.export_json_switch, conf.get("export_json", False)),
            (self.plan_days_dropdown, self._plan_days_value(conf)),
            (self.detail_weeks_dropdown, self._detail_weeks_value(conf)),
            (self.gdrive_folder_field, conf.get("gdrive_folder_name", GDRIVE_DEFAULT_FOLDER_NAME)),
            (self.gdrive_folder_id_field, conf.get("gdrive_folder_id", "")),
            (self.gdrive_auto_sync_switch, conf.get("gdrive_auto_sync", True)),
        ]

    def _remember_shown_values(self) -> None:
        """Merkt die aktuell angezeigten Werte als „gespeichert“."""
        self._shown_values = {id(field): field.value for field, _ in self._field_values({})}

    def _toggle_profile_panel(self, e=None):
        self._profile_panel_open = not self._profile_panel_open
        self.profile_fallback_box.visible = self._profile_panel_open
        self.profile_toggle_text.value = (
            "▾ Profil-Rückfallwerte ausblenden"
            if self._profile_panel_open
            else "▸ Profil-Rückfallwerte (Max HR, Alter, VO2max)"
        )
        self._safe_update()

    @staticmethod
    def _profile_summary_text(profile: dict) -> str:
        """Kurzfassung des tagesaktuellen Profils für die Einstellungen."""
        cyc = (profile or {}).get("cycling") or {}
        run = (profile or {}).get("running") or {}
        body = (profile or {}).get("body") or {}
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
            sec = run["threshold_pace_sec_per_km"]
            parts.append(f"Schwellen-Pace {sec // 60}:{sec % 60:02d}/km")
        if cyc.get("vo2max"):
            parts.append(f"VO2max {cyc['vo2max']:g}")
        if cyc.get("max_hr"):
            parts.append(f"Max HR {cyc['max_hr']}")
        if cyc.get("age"):
            parts.append(f"Alter {cyc['age']}")
        return "Aktuell aus Intervals.icu: " + (" · ".join(parts) if parts else "keine Werte")

    def _apply_athlete_label(self, name, athlete_id):
        display = f"{name} ({athlete_id})" if (name and athlete_id) else (name or athlete_id)
        self.athlete_text.value = f"Athlet: {display}" if display else "Athlet: Noch nicht geladen"

    def _apply_drive_status(self):
        connected = self.gdrive.is_authenticated()
        has_creds = self.gdrive.has_credentials()

        self.gdrive_status_icon.name = (ft.Icons.CHECK_CIRCLE_ROUNDED if connected
                                        else ft.Icons.RADIO_BUTTON_UNCHECKED_ROUNDED)
        self.gdrive_status_icon.color = ft.Colors.GREEN_400 if connected else TEXT_MUTED

        expired = bool(getattr(self.gdrive, "is_login_expired", lambda: False)())
        if connected:
            self.gdrive_status_text.value = "Verbunden – bereit für den Gemini-Notebook-Sync"
            self.gdrive_status_text.color = ft.Colors.GREEN_300
        elif expired:
            self.gdrive_status_text.value = "Anmeldung abgelaufen – bitte neu verbinden"
            self.gdrive_status_text.color = ft.Colors.RED_300
        elif has_creds and getattr(self.gdrive, "uses_builtin_credentials", lambda: False)():
            self.gdrive_status_text.value = "Bereit – tippe auf „Google-Konto“ und melde dich an"
            self.gdrive_status_text.color = ft.Colors.AMBER_300
        elif has_creds:
            self.gdrive_status_text.value = "Zugangsdaten hinterlegt – noch nicht verbunden"
            self.gdrive_status_text.color = ft.Colors.AMBER_300
        else:
            self.gdrive_status_text.value = "Keine Google-Zugangsdaten hinterlegt"
            self.gdrive_status_text.color = TEXT_MUTED

        self.gdrive_connect_btn.disabled = not has_creds

        if self.on_drive_state_changed:
            self.on_drive_state_changed()

    def _safe_update(self):
        try:
            self.app_page.update()
        except Exception:
            pass

    def _ui(self, fn):
        try:
            self.app_page.loop.call_soon_threadsafe(fn)
        except Exception as ex:
            debug_log(f"[SettingsView] UI-Update verworfen: {ex}")

    # =====================================================================
    # Intervals.icu Profil laden
    # =====================================================================

    def on_test_api_clicked(self, e):
        api_key = (self.api_key_field.value or "").strip()
        if not api_key:
            self.notify("Bitte zuerst den Intervals.icu API-Key eingeben.", is_error=True)
            return

        self.test_api_btn.disabled = True
        self.app_page.update()

        def task():
            try:
                session = self.api.create_session(api_key)
                # Nur anzeigen, nicht speichern: Die Werte werden bei jedem Export neu
                # gezogen. Gespeichert würden sie wieder zu festen, veraltenden Zahlen.
                profile = self.api.build_current_profile(session, self.storage.get_all())
                prof = self.api.get_athlete_profile(session)

                athlete_id = prof["athlete_id"]
                athlete_name = prof.get("athlete_name", "")
                self.storage.save_all({"athlete_id": athlete_id, "athlete_name": athlete_name,
                                       "api_key": api_key})
                summary = self._profile_summary_text(profile)

                def update_ui():
                    self._apply_athlete_label(athlete_name, athlete_id)
                    self.profile_summary.value = summary
                    self.test_api_btn.disabled = False
                    self.notify(f"✓ Verbunden: {athlete_name or athlete_id}")
                    self.app_page.update()

                self._ui(update_ui)
            except Exception as ex:
                def on_error():
                    self.test_api_btn.disabled = False
                    self.notify(friendly_error(ex), is_error=True)
                    self.app_page.update()
                self._ui(on_error)

        self.app_page.run_thread(task)

    # =====================================================================
    # Google Drive
    # =====================================================================

    @staticmethod
    def _credential_field(label: str, hint: str, lines: int = 2) -> ft.TextField:
        """Eingabefeld für technische Werte — ohne jede Autokorrektur.

        Die Tastatur würde sonst korrigierend eingreifen: Aus `accounts.google.com`
        wurde in einem Test `Accounts.google.com`, was die Zugangsdaten unbrauchbar
        macht. Für IDs und Schlüssel ist jede Textkorrektur schädlich.
        """
        return ft.TextField(
            label=label,
            hint_text=hint,
            multiline=True,
            min_lines=lines,
            max_lines=lines + 2,
            text_size=12,
            border_radius=12,
            autocorrect=False,
            capitalization=ft.TextCapitalization.NONE,
            keyboard_type=ft.KeyboardType.VISIBLE_PASSWORD,
        )

    def on_credentials_clicked(self, e):
        """Dialog für die eigenen Google-Zugangsdaten.

        Vorgesehener Weg ist die Auswahl der heruntergeladenen `client_secrets.json`
        über den System-Dialog — abtippen muss niemand etwas. Die Felder darunter
        sind der Rückfallweg, falls die Datei nicht auf dem Gerät liegt.
        """
        id_field = self._credential_field(
            "Client-ID", "…apps.googleusercontent.com", lines=2)
        secret_field = self._credential_field("Client-Secret", "GOCSPX-…", lines=1)
        status = ft.Text("", size=12, color=TEXT_MUTED, no_wrap=False)

        def finish(message: str):
            dialogs.dismiss(self.app_page, dlg)
            self._apply_drive_status()
            self.notify(message)
            self._safe_update()

        def save(_):
            try:
                self.gdrive.save_credentials(id_field.value, secret_field.value)
            except Exception as ex:
                self.notify(str(ex), is_error=True)
                return
            finish("✓ Google-Zugangsdaten gespeichert. Jetzt Konto verbinden.")

        def pick_file(_):
            if not self.file_picker:
                self.notify("Datei-Auswahl steht auf dieser Plattform nicht bereit.",
                            is_error=True)
                return

            async def choose():
                try:
                    files = await self.file_picker.pick_files(
                        dialog_title="client_secrets.json auswählen",
                        allow_multiple=False,
                        # with_data: Auf Android liefert der System-Dialog nur einen
                        # Content-URI, keinen Dateipfad — der Inhalt muss also
                        # mitgeliefert werden.
                        with_data=True,
                    )
                except Exception as ex:
                    self.notify(f"Datei-Auswahl fehlgeschlagen: {ex}", is_error=True)
                    return

                if not files:
                    return

                picked = files[0]
                data = picked.bytes
                if data is None and picked.path:
                    try:
                        with open(picked.path, "rb") as f:
                            data = f.read()
                    except Exception as ex:
                        self.notify(f"Datei nicht lesbar: {ex}", is_error=True)
                        return
                if not data:
                    self.notify("Die Datei ist leer oder konnte nicht gelesen werden.",
                                is_error=True)
                    return

                try:
                    self.gdrive.save_credentials(data.decode("utf-8"))
                except Exception as ex:
                    status.value = str(ex)
                    status.color = ft.Colors.RED_300
                    self._safe_update()
                    return

                finish(f"✓ Zugangsdaten aus {picked.name} übernommen. Jetzt Konto verbinden.")

            self.app_page.run_task(choose)

        dlg = ft.AlertDialog(
            title=ft.Text("Google-Zugangsdaten", size=16, weight=ft.FontWeight.BOLD),
            content=ft.Container(
                content=ft.Column(
                    [
                        ft.Text(
                            ("Nicht nötig: Die App bringt eigene Google-Zugangsdaten mit. "
                             "Nur wer ein eigenes Google-Cloud-Projekt nutzen will: " if
                             getattr(self.gdrive, "uses_builtin_credentials", lambda: False)()
                             else "")
                            + "Lade in der Google Cloud Console die JSON-Datei deiner "
                            "OAuth-Client-ID (Typ 'Desktop-App') herunter und wähle sie "
                            "hier aus.",
                            size=12, color=TEXT_MUTED,
                        ),
                        ft.Button(
                            content="📁 client_secrets.json auswählen",
                            on_click=pick_file,
                            style=ft.ButtonStyle(
                                bgcolor="#1976D2", color=ft.Colors.WHITE,
                                padding=ft.Padding(left=14, right=14, top=12, bottom=12),
                                shape=ft.RoundedRectangleBorder(radius=14),
                            ),
                            expand=True,
                            width=float("inf"),
                        ),
                        status,
                        ft.Divider(height=14, color=COLOR_OUTLINE),
                        ft.Text("Falls die Datei nicht auf diesem Gerät liegt, beide Werte "
                                "direkt eintragen:", size=11, color=TEXT_MUTED),
                        id_field,
                        secret_field,
                    ],
                    spacing=10,
                    tight=True,
                    scroll=ft.ScrollMode.AUTO,
                ),
                width=340,
            ),
            actions=[
                ft.TextButton("Abbrechen", on_click=lambda _: dialogs.dismiss(self.app_page, dlg)),
                ft.Button("Manuell speichern", on_click=save,
                          style=ft.ButtonStyle(bgcolor="#00875A", color=ft.Colors.WHITE)),
            ],
            actions_alignment=ft.MainAxisAlignment.END,
        )
        dialogs.show(self.app_page, dlg)

    def on_gdrive_connect_clicked(self, e):
        if self.gdrive.is_authenticated():
            self._show_disconnect_dialog()
        else:
            self._start_login()

    def _show_disconnect_dialog(self):
        def disconnect(_):
            self.gdrive.disconnect()
            dialogs.dismiss(self.app_page, dlg)
            self._apply_drive_status()
            self.notify("Google-Drive-Verbindung getrennt.")
            self._safe_update()

        dlg = ft.AlertDialog(
            title=ft.Row(
                [ft.Icon(ft.Icons.CLOUD_DONE_ROUNDED, color="#7DDC97", size=22),
                 ft.Text("Google Drive verbunden", size=16, weight=ft.FontWeight.BOLD)],
                spacing=8,
            ),
            content=ft.Text("Dein Google-Konto ist verbunden und bereit für automatische Syncs.", size=13),
            actions=[
                ft.TextButton("Abbrechen", on_click=lambda _: dialogs.dismiss(self.app_page, dlg)),
                ft.Button("Verbindung trennen", on_click=disconnect,
                          style=ft.ButtonStyle(bgcolor=ft.Colors.RED_700, color=ft.Colors.WHITE)),
            ],
            actions_alignment=ft.MainAxisAlignment.END,
        )
        dialogs.show(self.app_page, dlg)

    def _start_login(self):
        """Startet den Loopback-OAuth-Flow.

        Der frühere Weg verlangte, einen Code aus dem Browser abzutippen, und stützte
        sich auf Googles abgeschaltetes OOB-Verfahren. Jetzt fängt die App die
        Weiterleitung über einen kurzlebigen lokalen Server selbst ab.
        """
        try:
            flow = self.gdrive.begin_auth()
            auth_url = flow.start()
        except Exception as ex:
            self.notify(str(ex), is_error=True)
            return

        status = ft.Text("Warte auf die Bestätigung im Browser...", size=12, color=TEXT_MUTED)

        def cancel(_):
            flow.close()
            dialogs.dismiss(self.app_page, dlg)

        dlg = ft.AlertDialog(
            title=ft.Row(
                [ft.Icon(ft.Icons.LOCK_ROUNDED, color="#FFE082", size=22),
                 ft.Text("Google-Anmeldung", size=16, weight=ft.FontWeight.BOLD)],
                spacing=8,
            ),
            content=ft.Container(
                content=ft.Column(
                    [
                        ft.Text("Melde dich im Browser bei Google an und bestätige den Zugriff. "
                                "Danach kehrst du automatisch hierher zurück.",
                                size=13),
                        ft.Button(
                            "Google-Anmeldung öffnen ↗",
                            icon=ft.Icons.OPEN_IN_BROWSER_ROUNDED,
                            url=auth_url,
                            style=ft.ButtonStyle(bgcolor="#1976D2", color=ft.Colors.WHITE,
                                                 shape=ft.RoundedRectangleBorder(radius=14)),
                        ),
                        status,
                    ],
                    spacing=12,
                    tight=True,
                ),
                width=340,
            ),
            actions=[ft.TextButton("Abbrechen", on_click=cancel)],
            actions_alignment=ft.MainAxisAlignment.END,
        )
        dialogs.show(self.app_page, dlg)

        def report(text: str):
            """Zwischenstände im Dialog anzeigen, damit klar ist, dass es weitergeht."""
            def apply():
                status.value = text
                self.app_page.update()
            self._ui(apply)

        def wait_for_login():
            try:
                self.gdrive.complete_auth(flow, log_cb=report)
                success, message = True, "✓ Google Drive erfolgreich verbunden!"
            except Exception as ex:
                success, message = False, f"Anmeldung fehlgeschlagen: {ex}"

            def finish():
                if success:
                    dialogs.dismiss(self.app_page, dlg)
                else:
                    # Bei einem Fehlschlag bleibt der Dialog offen, damit sich die
                    # Anmeldung ohne Umweg über die Einstellungen wiederholen lässt.
                    status.value = message
                    status.color = ft.Colors.RED_300
                self._apply_drive_status()
                self.notify(message, is_error=not success)
                self.app_page.update()

            self._ui(finish)

        self.app_page.run_thread(wait_for_login)

    # =====================================================================
    # Speichern
    # =====================================================================

    def on_save_clicked(self, e):
        ok = self.storage.save_all({
            "api_key": (self.api_key_field.value or "").strip(),
            "max_hr": (self.max_hr_field.value or "").strip(),
            "age": (self.age_field.value or "").strip(),
            "vo2max": (self.vo2max_field.value or "").strip(),
            "include_wellness": self.wellness_switch.value,
            "export_json": self.export_json_switch.value,
            "plan_days_ahead": self.plan_days_dropdown.value or str(export_helpers.PLAN_DAYS_DEFAULT),
            "detail_weeks": self.detail_weeks_dropdown.value or str(export_helpers.DETAIL_WEEKS_DEFAULT),
            "gdrive_folder_name": (self.gdrive_folder_field.value or "").strip() or GDRIVE_DEFAULT_FOLDER_NAME,
            "gdrive_folder_id": (self.gdrive_folder_id_field.value or "").strip(),
            "gdrive_auto_sync": self.gdrive_auto_sync_switch.value,
        })
        if ok is False:
            self.notify("Einstellungen konnten nicht dauerhaft gespeichert werden "
                        "(Details im Protokoll).", is_error=True)
            return
        self._remember_shown_values()
        self.notify("✓ Einstellungen gespeichert.")
