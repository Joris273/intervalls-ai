"""Anzeige von Dialogen, Bottom-Sheets und Toasts über die Flet-Dialog-API.

Hintergrund: Bis Flet 0.70 wurden SnackBar, AlertDialog und BottomSheet angezeigt,
indem man sie an `page.overlay` anhängte und `open = True` setzte. Seit der
Dialog-Überarbeitung verwaltet Flet DialogControls in einem eigenen Stack
(`page.show_dialog()` / `page.pop_dialog()`), der von `page.overlay` getrennt ist.
Der alte Weg zeigt auf Flet 0.86 nichts Verlässliches mehr an — und weil sämtliche
Fehlermeldungen der App über SnackBars laufen, blieb der Nutzer im Fehlerfall ohne
jede Rückmeldung.

Zusätzlich wurden Snackbars beim alten Weg nie wieder aus `page.overlay` entfernt,
sodass die Liste über die Laufzeit unbegrenzt wuchs.
"""
import flet as ft

# Anzeigedauer für Toasts in Millisekunden.
TOAST_DURATION_MS = 4000

COLOR_ERROR = "#BA1A1A"
COLOR_SUCCESS = "#006C4C"


def show(page: ft.Page, dialog) -> None:
    """Zeigt einen DialogControl (SnackBar, AlertDialog, BottomSheet) an."""
    if hasattr(page, "show_dialog"):
        page.show_dialog(dialog)
        return

    # Fallback für Flet < 0.70, damit die App auf älteren Runtimes nicht stumm bleibt.
    dialog.open = True
    page.overlay.append(dialog)
    page.update()


def dismiss(page: ft.Page, dialog=None) -> None:
    """Schließt den obersten Dialog bzw. den übergebenen Dialog."""
    if hasattr(page, "pop_dialog"):
        page.pop_dialog()
        return

    if dialog is not None:
        dialog.open = False
        if dialog in getattr(page, "overlay", []):
            page.overlay.remove(dialog)
        page.update()


def toast(page: ft.Page, message: str, is_error: bool = False) -> None:
    """Zeigt eine kurze Rückmeldung als SnackBar."""
    show(
        page,
        ft.SnackBar(
            content=ft.Text(message, color=ft.Colors.WHITE, size=13, weight=ft.FontWeight.W_500),
            bgcolor=COLOR_ERROR if is_error else COLOR_SUCCESS,
            duration=TOAST_DURATION_MS,
        ),
    )
