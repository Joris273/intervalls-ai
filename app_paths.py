"""Plattformneutrale App-Verzeichnisse für Desktop- und Android-Version.

Hintergrund: Bisher schrieben beide Versionen ihre Daten an ungeeignete Orte —
die Desktop-Version relativ zum aktuellen Arbeitsverzeichnis (bei einem Start aus
einem schreibgeschützten Pfad schlägt das Speichern fehl), die Android-Version in
das App-Bundle-Verzeichnis, das bei jedem App-Update neu entpackt wird und dabei
Einstellungen und Historien-Cache verliert.

Dieses Modul liefert ein Verzeichnis, das auf beiden Plattformen schreibbar und
update-sicher ist, und migriert vorhandene Dateien von den Altlagen dorthin.
"""
import os
import shutil

APP_DIR_NAME = "IntervalsAI"


def app_data_dir() -> str:
    """Schreibbares, update-sicheres Datenverzeichnis für Konfiguration und Cache.

    Flet setzt FLET_APP_STORAGE_DATA sowohl auf Android als auch im Desktop-Modus
    auf ein von der Plattform bereitgestelltes, persistentes Verzeichnis. Fehlt die
    Variable (reine CustomTkinter-Desktop-App), wird das betriebssystemübliche
    Nutzerdatenverzeichnis verwendet.
    """
    directory = os.environ.get("FLET_APP_STORAGE_DATA")

    if not directory:
        if os.name == "nt":
            base = os.environ.get("APPDATA") or os.path.expanduser("~")
        else:
            base = os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
        directory = os.path.join(base, APP_DIR_NAME)

    os.makedirs(directory, exist_ok=True)
    return directory


def exports_dir() -> str:
    """Ablage für erzeugte Markdown-/JSON-Exporte."""
    directory = os.path.join(app_data_dir(), "exports")
    os.makedirs(directory, exist_ok=True)
    return directory


def data_file(filename: str) -> str:
    """Vollständiger Pfad einer Datei im App-Datenverzeichnis."""
    return os.path.join(app_data_dir(), filename)


def migrate_legacy_file(filename: str, legacy_dirs, target_dir: str = None) -> str:
    """Verschiebt eine Datei einmalig aus einem Altverzeichnis ins Datenverzeichnis.

    Gibt den Zielpfad zurück — unabhängig davon, ob migriert wurde. Bereits am Ziel
    vorhandene Dateien bleiben unangetastet, damit eine vergessene Altdatei niemals
    den aktuellen Stand überschreibt.

    `target_dir` ist explizit angebbar, damit Tests mit einem temporären Verzeichnis
    arbeiten können, ohne echte Nutzerdaten anzufassen.
    """
    target = os.path.join(target_dir, filename) if target_dir else data_file(filename)
    if os.path.exists(target):
        return target

    for legacy_dir in legacy_dirs:
        if not legacy_dir:
            continue
        source = os.path.join(legacy_dir, filename)
        if os.path.exists(source) and os.path.abspath(source) != os.path.abspath(target):
            try:
                shutil.move(source, target)
                return target
            except Exception:
                # Migration ist Komfort, kein Muss: schlägt sie fehl (etwa weil die
                # Altdatei in einem schreibgeschützten Bundle liegt), wird kopiert.
                try:
                    shutil.copy2(source, target)
                    return target
                except Exception:
                    pass

    return target
