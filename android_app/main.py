"""Intervals.icu AI-Exporter Android-App (Material 3).

Haupteinstiegspunkt mit AppBar, Bottom Navigation und Google-Drive-Sync.
"""
import os
import sys

import flet as ft

# Pfadinitialisierung: im gebauten Bundle liegen intervals_analysis.py und
# app_paths.py neben main.py, im Entwicklungsmodus eine Ebene darüber.
APP_DIR = os.path.dirname(os.path.abspath(__file__))
PARENT_DIR = os.path.abspath(os.path.join(APP_DIR, ".."))
for path in (APP_DIR, PARENT_DIR):
    if path not in sys.path:
        sys.path.insert(0, path)

from app_log import debug_log
from config import APP_NAME, VERSION, COLOR_BACKGROUND, TEXT_MUTED
from services.storage_service import StorageService
from services.intervals_api import IntervalsApiService
from services.gdrive_sync import GDriveSyncService
from ui import dialogs
from ui.task_runner import TaskRunner
from ui.quick_view import QuickView
from ui.history_view import HistoryView
from ui.settings_view import SettingsView

# Referenzmaße für die PC-Vorschau (Pixel 10 Pro, 412 x 890 dp).
PREVIEW_WIDTH = 412
PREVIEW_HEIGHT = 890
MOBILE_PLATFORMS = {ft.PagePlatform.ANDROID, ft.PagePlatform.IOS}


def main(page: ft.Page):
    page.title = f"{APP_NAME} v{VERSION}"
    page.bgcolor = COLOR_BACKGROUND
    page.padding = ft.Padding(left=12, right=12, top=2, bottom=2)

    # Fenstermaße nur in der Desktop-Vorschau setzen; auf dem Gerät bestimmt das
    # System die Größe.
    if getattr(page, "platform", None) not in MOBILE_PLATFORMS:
        try:
            page.window.width = PREVIEW_WIDTH
            page.window.height = PREVIEW_HEIGHT
            page.window.min_width = 320
            page.window.min_height = 550
        except Exception:
            pass

    def notify(message: str, is_error: bool = False):
        """Zeigt eine Rückmeldung. Fehler hier werden protokolliert, nicht verschluckt."""
        try:
            dialogs.toast(page, message, is_error=is_error)
        except Exception as ex:
            debug_log(f"[notify] Meldung konnte nicht angezeigt werden: {ex} | Text: {message}")

    # Services. Speicherfehler erreichen die Nutzerin, statt still zu scheitern.
    storage = StorageService(page=page, on_error=lambda msg: notify(msg, is_error=True))
    intervals_api = IntervalsApiService()
    gdrive_sync = GDriveSyncService(storage_service=storage)
    task_runner = TaskRunner()

    # Gespeichertes Farbschema anwenden (war zuvor fest auf Dunkel verdrahtet).
    page.theme_mode = (ft.ThemeMode.LIGHT if str(storage.get("theme_mode", "dark")).lower() == "light"
                       else ft.ThemeMode.DARK)

    drive_icon = ft.Icon(ft.Icons.CLOUD_OFF_ROUNDED, size=16)
    drive_label = ft.Text("Drive", size=11, color=TEXT_MUTED, weight=ft.FontWeight.W_500)

    def refresh_drive_badge():
        """Hält das AppBar-Symbol mit dem echten Verbindungsstatus im Gleichlauf.

        Zuvor wurde der Status einmal beim Start ermittelt und danach nie wieder —
        nach dem Verbinden oder Trennen zeigte die AppBar dauerhaft den alten Stand.
        """
        connected = gdrive_sync.is_authenticated()
        drive_icon.name = ft.Icons.CLOUD_DONE_ROUNDED if connected else ft.Icons.CLOUD_OFF_ROUNDED
        drive_icon.color = ft.Colors.GREEN_400 if connected else TEXT_MUTED
        drive_label.color = ft.Colors.GREEN_300 if connected else TEXT_MUTED
        page.update()

    refresh_drive_badge()

    # Ermöglicht das Speichern der Exporte über den System-Dialog. Ohne diesen Weg
    # lägen die Dateien in einem App-privaten Verzeichnis, an das man auf dem
    # Smartphone nicht herankommt.
    file_picker = ft.FilePicker()
    try:
        page.services.append(file_picker)
    except Exception as ex:
        debug_log(f"[main] FilePicker nicht verfügbar: {ex}")
        file_picker = None

    quick_view = QuickView(page, storage, intervals_api, gdrive_sync, notify, task_runner, file_picker)
    history_view = HistoryView(page, storage, intervals_api, gdrive_sync, notify, task_runner, file_picker)
    settings_view = SettingsView(page, storage, intervals_api, gdrive_sync, notify, task_runner,
                                 on_drive_state_changed=refresh_drive_badge,
                                 file_picker=file_picker)

    page.appbar = ft.AppBar(
        leading=ft.Container(
            content=ft.Icon(ft.Icons.DIRECTIONS_BIKE_ROUNDED, color="#A8C7FA", size=24),
            padding=ft.Padding(left=14, top=0, right=0, bottom=0),
        ),
        leading_width=38,
        title=ft.Row(
            [
                ft.Text("Intervals.icu", size=18, weight=ft.FontWeight.W_800),
                ft.Container(
                    content=ft.Text("AI", size=10, weight=ft.FontWeight.BOLD, color="#A8C7FA"),
                    bgcolor=ft.Colors.with_opacity(0.18, "#A8C7FA"),
                    padding=ft.Padding(left=6, right=6, top=2, bottom=2),
                    border_radius=6,
                ),
            ],
            spacing=6,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        ),
        actions=[
            ft.Container(
                content=ft.Row([drive_icon, drive_label], spacing=4),
                bgcolor="#1E1F25",
                padding=ft.Padding(left=8, right=8, top=4, bottom=4),
                border_radius=12,
                margin=ft.Margin(right=14, top=0, bottom=0, left=0),
                tooltip="Status der Google-Drive-Verbindung",
            )
        ],
        bgcolor=COLOR_BACKGROUND,
        elevation=0,
        center_title=False,
    )

    content_area = ft.Container(content=quick_view, expand=True)
    views = [quick_view, history_view, settings_view]

    def on_nav_change(e):
        view = views[e.control.selected_index]
        content_area.content = view
        # Jede View liest ihren Stand beim Einblenden neu. Zuvor zeigten die
        # Einstellungen dauerhaft die Werte vom App-Start, obwohl der Quick-Export
        # zwischenzeitlich Athleten-ID und Einheitenzahl geschrieben hatte.
        try:
            view.refresh()
        except Exception as ex:
            debug_log(f"[on_nav_change] refresh fehlgeschlagen: {ex}")
        page.update()

    page.navigation_bar = ft.NavigationBar(
        selected_index=0,
        destinations=[
            ft.NavigationBarDestination(icon=ft.Icons.BOLT_ROUNDED, label="Quick-Export"),
            ft.NavigationBarDestination(icon=ft.Icons.AUTO_STORIES_ROUNDED, label="Historie"),
            ft.NavigationBarDestination(icon=ft.Icons.SETTINGS_ROUNDED, label="Einstellungen"),
        ],
        on_change=on_nav_change,
        bgcolor="#18191F",
        indicator_color="#2E313D",
    )

    page.add(content_area)


if __name__ == "__main__":
    # ft.app() ist seit Flet 0.80 veraltet und gibt eine DeprecationWarning aus.
    if hasattr(ft, "run"):
        ft.run(main)
    else:
        ft.app(target=main)
