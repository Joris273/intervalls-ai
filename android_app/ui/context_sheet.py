"""HRV-Kontext Bottom-Sheet im modernen Stock Android / Material 3 Design."""
import flet as ft

from config import HRV_CONTEXT_FACTORS, TEXT_MUTED
from ui import dialogs


def show_context_bottom_sheet(page: ft.Page, act_name: str, act_date: str, current_data: dict, on_save_cb):
    """Öffnet ein Material-3-Bottom-Sheet zur Erfassung von HRV-Einflüssen."""

    current_tags = list(current_data.get("tags", []))
    current_note = current_data.get("note", "")

    checkboxes = {}
    content_controls = [
        ft.Row(
            [
                ft.Container(
                    content=ft.Icon(ft.Icons.SPA_ROUNDED, color=ft.Colors.AMBER_400, size=24),
                    bgcolor=ft.Colors.with_opacity(0.15, ft.Colors.AMBER_400),
                    padding=8,
                    border_radius=12,
                ),
                ft.Column(
                    [
                        ft.Text("Besonderheiten / HRV-Kontext", size=17, weight=ft.FontWeight.W_700),
                        ft.Text(f"{act_date} · {act_name[:28]}", size=12, color=TEXT_MUTED),
                    ],
                    spacing=2,
                    expand=True,
                ),
            ],
            alignment=ft.MainAxisAlignment.START,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        ),
        ft.Text(
            "Wähle nicht-trainingsbedingte Einflussfaktoren, damit die KI Erholungs- "
            "und Leistungsdaten exakt interpretiert.",
            size=12,
            color=TEXT_MUTED,
        ),
        ft.Divider(height=16, color=ft.Colors.OUTLINE_VARIANT),
    ]

    for group_name, factors in HRV_CONTEXT_FACTORS.items():
        content_controls.append(
            ft.Container(
                content=ft.Text(group_name.upper(), size=12, weight=ft.FontWeight.BOLD,
                                color=ft.Colors.BLUE_200),
                padding=ft.Padding(top=8, bottom=4),
            )
        )
        for key, label in factors:
            cb = ft.Checkbox(
                label=label,
                value=(key in current_tags),
                label_style=ft.TextStyle(size=13, weight=ft.FontWeight.W_500),
            )
            checkboxes[key] = cb
            content_controls.append(cb)

    note_field = ft.TextField(
        label="Optionale Notiz",
        value=current_note,
        multiline=True,
        min_lines=2,
        max_lines=3,
        hint_text="z.B. Schlecht geschlafen, Wettkampf-Aufregung, Reise...",
        text_size=13,
        border_radius=12,
    )
    content_controls.append(ft.Container(content=note_field, padding=ft.Padding(top=10)))

    def close_sheet(e):
        dialogs.dismiss(page, sheet)

    def save_and_close(e):
        selected_tags = [k for k, cb in checkboxes.items() if cb.value]
        note_val = note_field.value.strip() if note_field.value else ""
        res = {"tags": selected_tags, "note": note_val}
        dialogs.dismiss(page, sheet)
        if on_save_cb:
            on_save_cb(res)

    actions = ft.Row(
        [
            ft.Button(
                content="Abbrechen",
                on_click=close_sheet,
                style=ft.ButtonStyle(color=TEXT_MUTED),
            ),
            ft.Button(
                content="Speichern",
                icon=ft.Icons.CHECK_ROUNDED,
                on_click=save_and_close,
                style=ft.ButtonStyle(
                    color=ft.Colors.WHITE,
                    bgcolor=ft.Colors.BLUE_700,
                    padding=ft.Padding(left=20, right=20, top=10, bottom=10),
                    shape=ft.RoundedRectangleBorder(radius=20),
                ),
            ),
        ],
        alignment=ft.MainAxisAlignment.END,
        spacing=10,
    )

    sheet_content = ft.Container(
        content=ft.Column(
            controls=[
                ft.Container(
                    content=ft.Column(content_controls, scroll=ft.ScrollMode.AUTO, spacing=4),
                    expand=True,
                ),
                ft.Container(content=actions, padding=ft.Padding(top=12)),
            ],
            tight=True,
        ),
        padding=20,
        height=540,
        bgcolor="#18191E",
        border_radius=ft.BorderRadius(top_left=24, top_right=24, bottom_left=0, bottom_right=0),
    )

    # Flet 0.86 hat diese beiden Argumente umbenannt: `is_scroll_controlled` heisst
    # jetzt `scrollable`, `enable_drag` heisst `draggable`. Mit den alten Namen warf
    # das Sheet beim Antippen einen TypeError — der Kontext-Knopf war damit tot.
    #
    # `scrollable=True` ist hier nicht optional: Es hebt die Halbhöhen-Grenze auf.
    # Ohne die Angabe ignoriert Flet die oben gesetzte Höhe von 540 und das Sheet
    # bleibt auf halber Höhe stehen.
    sheet = ft.BottomSheet(
        content=sheet_content,
        scrollable=True,
        draggable=True,
    )

    dialogs.show(page, sheet)
