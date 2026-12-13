"""Stellt den Python-Payload für den Android-Build zusammen.

Warum es diesen Schritt gibt: `flet build apk` verpackt das Projektverzeichnis, kennt
aber weder die im Projekt-Root liegenden gemeinsamen Module (`intervals_analysis.py`,
`app_paths.py`, `secure_store.py`) noch die Dateien, die *nicht* mit ausgeliefert
werden dürfen. Ohne dieses Staging landeten zuletzt Tests, veraltete `__pycache__`-
Verzeichnisse und sogar `client_secrets.json` in der APK — während umgekehrt beim
reinen CI-Build die gemeinsamen Module fehlten und die App beim Start abstürzte.

Ergebnis ist ein sauberes Verzeichnis `build/stage`, das genau das enthält, was die
App zur Laufzeit braucht — und sonst nichts.
"""
import ast
import contextlib
import io
import os
import shutil
import stat
import sys

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.abspath(os.path.join(BASE_DIR, ".."))


def _build_root() -> str:
    """Arbeitsverzeichnis für Staging und Flutter/Gradle-Build.

    Unter Windows bewusst **ausserhalb** des Projekts: Der Flutter-Build legt dort
    rund 18 500 Dateien (1,3 GB) mit Pfaden bis 261 Zeichen an. Im Projekt liegend
    brachte das die Google-Drive-Synchronisierung des Projektordners zum Scheitern.
    `%LOCALAPPDATA%` wird nicht synchronisiert und hält die Pfade kurz. In der CI
    (Linux, kein LOCALAPPDATA) bleibt es beim bisherigen Ort im Projekt.
    """
    explicit = os.environ.get("INTERVALSAI_BUILD_DIR")
    if explicit:
        return os.path.abspath(explicit)
    local = os.environ.get("LOCALAPPDATA")
    if local:
        return os.path.join(local, "IntervalsAI", "build")
    return os.path.join(BASE_DIR, "build")


BUILD_ROOT = _build_root()
STAGE_DIR = os.path.join(BUILD_ROOT, "stage")

# Wie viele Staging-Verzeichnisse durchprobiert werden, bevor aufgegeben wird.
# Hintergrund: Windows hält nach einem Build Handles auf einzelne Gradle-Dateien,
# sodass sich das Verzeichnis nicht mehr leeren lässt. Ein Build im Altbestand ist
# keine Option — Flet packt dann den Python-Payload unvollständig (im Ergebnis lag
# nur `ui/` im Bundle) und die App startet nicht. Deshalb: notfalls ausweichen.
STAGE_ROTATION_LIMIT = 8

# Aus android_app übernommene Dateien und Pakete.
APP_FILES = ["main.py", "config.py", "requirements.txt"]
APP_PACKAGES = ["services", "ui"]

# Was niemals ins Bundle gehört.
EXCLUDED_DIRS = {"__pycache__", ".pytest_cache", "build", "stage"}
EXCLUDED_SUFFIXES = (".pyc", ".pyo", ".bin", ".tmp", ".log", ".apk", ".idsig")
EXCLUDED_NAMES = {"client_secrets.json", ".crypto_key"}


def _is_excluded(filename: str) -> bool:
    if filename in EXCLUDED_NAMES:
        return True
    # Tests gehören in die Entwicklung, nicht in die ausgelieferte App.
    if filename.startswith("test_") or filename.endswith("_test.py"):
        return True
    return filename.endswith(EXCLUDED_SUFFIXES)


def _imported_names(path: str) -> set:
    """Alle in einer Datei importierten Top-Level-Namen."""
    try:
        with open(path, encoding="utf-8") as f:
            tree = ast.parse(f.read(), filename=path)
    except Exception as ex:
        print(f"  ! {path} nicht lesbar: {ex}")
        return set()

    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names.add(node.module.split(".")[0])
    return names


def discover_shared_modules() -> list:
    """Ermittelt, welche Module aus dem Projekt-Root die App tatsächlich braucht.

    Bewusst automatisch statt als gepflegte Liste: Eine hartkodierte Aufzählung
    muss bei jedem neuen gemeinsamen Modul mitgezogen werden — wird sie vergessen,
    baut alles fehlerfrei durch und die App stürzt erst auf dem Gerät mit
    `ModuleNotFoundError` ab. Genau das ist mit `export_support.py` passiert.

    Verfolgt Importe transitiv: Ein gestagetes Modul kann selbst weitere Module
    aus dem Root importieren.
    """
    available = {f[:-3] for f in os.listdir(ROOT_DIR)
                 if f.endswith(".py") and not f.startswith("test_")}

    # Startpunkte: alles, was aus android_app mitkommt.
    sources = [os.path.join(BASE_DIR, f) for f in APP_FILES if f.endswith(".py")]
    for package in APP_PACKAGES:
        for root, dirs, files in os.walk(os.path.join(BASE_DIR, package)):
            dirs[:] = [d for d in dirs if d not in EXCLUDED_DIRS]
            sources.extend(os.path.join(root, f) for f in files
                           if f.endswith(".py") and not _is_excluded(f))

    needed, seen = set(), set()
    queue = list(sources)
    while queue:
        path = queue.pop()
        if path in seen:
            continue
        seen.add(path)
        for name in _imported_names(path) & available:
            if name not in needed:
                needed.add(name)
                queue.append(os.path.join(ROOT_DIR, f"{name}.py"))

    return sorted(f"{name}.py" for name in needed)


def _force_remove(func, path, _exc_info):
    """Entfernt auch schreibgeschützte Dateien.

    Ein vorangegangener Flet-Build legt unter `stage/build` Gradle- und
    Flutter-Artefakte ab, die unter Windows als schreibgeschützt markiert sind.
    `shutil.rmtree` scheitert daran mit „Zugriff verweigert", sodass sich das
    Staging beim zweiten Lauf nicht mehr neu aufbauen liesse.
    """
    try:
        os.chmod(path, stat.S_IWRITE)
        func(path)
    except Exception as ex:
        print(f"  ! konnte {path} nicht entfernen: {ex}")


def _pick_fresh_stage(base: str) -> str:
    """Liefert ein garantiert leeres Staging-Verzeichnis.

    Bevorzugt `base` selbst. Lässt es sich nicht restlos entfernen — unter Windows
    hält Gradle gelegentlich Handles auf seine Zwischendateien —, wird auf `base2`,
    `base3` … ausgewichen. Ein Build in einem Altbestand ist ausdrücklich keine
    Alternative: Flet packt dann unvollständig und die App startet nicht.
    """
    for attempt in range(1, STAGE_ROTATION_LIMIT + 1):
        candidate = base if attempt == 1 else f"{base}{attempt}"
        if not os.path.exists(candidate):
            return candidate

        shutil.rmtree(candidate, onexc=_force_remove)
        if not os.path.exists(candidate):
            return candidate

        print(f"  {os.path.basename(candidate)} ist blockiert — weiche aus.")

    raise RuntimeError(
        f"Kein freies Staging-Verzeichnis gefunden (bis {base}{STAGE_ROTATION_LIMIT}).\n"
        "Bitte offene Editoren/Explorer-Fenster im build-Ordner schliessen "
        "oder den build-Ordner manuell löschen."
    )


def cleanup_old_stages(base: str, keep: str) -> None:
    """Räumt ausgewichene Staging-Verzeichnisse auf, soweit möglich."""
    parent = os.path.dirname(base)
    prefix = os.path.basename(base)
    if not os.path.isdir(parent):
        return

    for entry in os.listdir(parent):
        path = os.path.join(parent, entry)
        if path == keep or not entry.startswith(prefix) or not os.path.isdir(path):
            continue
        shutil.rmtree(path, onexc=lambda *_: None)


def _copy_package(name: str, stage: str) -> int:
    source = os.path.join(BASE_DIR, name)
    target = os.path.join(stage, name)
    copied = 0

    for root, dirs, files in os.walk(source):
        dirs[:] = [d for d in dirs if d not in EXCLUDED_DIRS]
        rel_root = os.path.relpath(root, source)
        dest_root = target if rel_root == "." else os.path.join(target, rel_root)
        os.makedirs(dest_root, exist_ok=True)

        for filename in files:
            if _is_excluded(filename):
                continue
            shutil.copy2(os.path.join(root, filename), os.path.join(dest_root, filename))
            copied += 1

    return copied


# Eingebauter Google-OAuth-Client (Typ „Desktop-App“). Er wird beim Staging aus einer
# Datei ausserhalb des Repositorys erzeugt und liegt nur im Build, nie im Quellcode.
# Google behandelt Client-ID und -Secret installierter Apps ausdrücklich nicht als
# geheim; der Schutz kommt von PKCE und davon, dass jede Person sich selbst anmeldet
# (Scope drive.file: jeder sieht nur die eigenen, von der App angelegten Dateien).
BUILTIN_OAUTH_MODULE = "oauth_builtin"
DEFAULT_OAUTH_CLIENT_FILE = os.path.expanduser("~/.intervalsai/oauth_client.json")


def _read_oauth_client(path: str):
    """(client_id, client_secret) aus einer heruntergeladenen client_secrets-Datei."""
    import json
    with open(path, encoding="utf-8") as f:
        cfg = json.load(f)
    section = cfg.get("installed") or cfg.get("web") or {}
    client_id = (section.get("client_id") or "").strip()
    client_secret = (section.get("client_secret") or "").strip()
    if not client_id.endswith(".apps.googleusercontent.com") or not client_secret:
        raise ValueError(f"{path}: client_id oder client_secret fehlt bzw. ist ungültig")
    return client_id, client_secret


def write_builtin_oauth(stage: str) -> bool:
    """Schreibt `oauth_builtin.py` ins Staging, falls eine Client-Datei vorhanden ist."""
    path = os.environ.get("INTERVALSAI_OAUTH_CLIENT") or DEFAULT_OAUTH_CLIENT_FILE
    if path.lower() == "none" or not os.path.exists(path):
        return False
    client_id, client_secret = _read_oauth_client(path)
    with open(os.path.join(stage, f"{BUILTIN_OAUTH_MODULE}.py"), "w", encoding="utf-8") as f:
        f.write('"""Beim Build erzeugt (prepare_bundle.py). Nicht einchecken."""\n')
        f.write(f"CLIENT_ID = {client_id!r}\n")
        f.write(f"CLIENT_SECRET = {client_secret!r}\n")
    return True


def build_stage() -> str:
    """Baut ein frisches Staging-Verzeichnis auf und gibt seinen Pfad zurück.

    Das Verzeichnis ist garantiert leer. Ein Build im Altbestand ist keine Option:
    Liegt dort bereits ein `build/`-Ordner, packt Flet den Python-Payload
    unvollständig — es landete dann nur `ui/` im Bundle und die App startete nicht.
    """
    stage = _pick_fresh_stage(STAGE_DIR)
    os.makedirs(stage, exist_ok=True)
    cleanup_old_stages(STAGE_DIR, keep=stage)

    copied = []
    shared_modules = discover_shared_modules()
    if not shared_modules:
        raise RuntimeError("Keine gemeinsamen Module erkannt — das kann nicht stimmen.")

    for module in shared_modules:
        source = os.path.join(ROOT_DIR, module)
        if not os.path.exists(source):
            raise FileNotFoundError(
                f"Gemeinsames Modul fehlt: {source}. Ohne dieses Modul startet die App nicht."
            )
        shutil.copy2(source, os.path.join(stage, module))
        copied.append(module)

    for filename in APP_FILES:
        source = os.path.join(BASE_DIR, filename)
        if os.path.exists(source):
            shutil.copy2(source, os.path.join(stage, filename))
            copied.append(filename)

    for package in APP_PACKAGES:
        count = _copy_package(package, stage)
        copied.append(f"{package}/ ({count} Dateien)")

    pyproject = os.path.join(BASE_DIR, "pyproject.toml")
    if os.path.exists(pyproject):
        shutil.copy2(pyproject, os.path.join(stage, "pyproject.toml"))
        copied.append("pyproject.toml")

    builtin = write_builtin_oauth(stage)
    copied.append(f"{BUILTIN_OAUTH_MODULE}.py (eingebauter OAuth-Client)" if builtin
                  else "– kein eingebauter OAuth-Client (Nutzer importieren eigenen)")

    print(f"Staging-Verzeichnis aufgebaut: {stage}")
    for entry in copied:
        print(f"  + {entry}")

    _verify(stage)
    return stage


def _verify(stage: str) -> None:
    """Prüft, dass das Staging vollständig und frei von Ballast ist."""
    problems = []

    required = discover_shared_modules() + ["main.py", "config.py"]
    for filename in required:
        if not os.path.exists(os.path.join(stage, filename)):
            problems.append(f"fehlt: {filename}")

    # Gegenprobe: Löst sich jeder Import auf etwas auf, das im Bundle liegt? Ein
    # fehlendes Modul faellt sonst erst auf dem Geraet auf.
    staged = {f[:-3] for f in os.listdir(stage) if f.endswith(".py")}
    staged |= set(APP_PACKAGES)
    root_modules = {f[:-3] for f in os.listdir(ROOT_DIR) if f.endswith(".py")}
    for root, dirs, files in os.walk(stage):
        for filename in files:
            if not filename.endswith(".py"):
                continue
            for name in _imported_names(os.path.join(root, filename)):
                if name in root_modules and name not in staged:
                    problems.append(
                        f"{os.path.relpath(os.path.join(root, filename), stage)} "
                        f"importiert '{name}', das nicht gestaged wurde")

    for package in APP_PACKAGES:
        if not os.path.exists(os.path.join(stage, package, "__init__.py")):
            problems.append(f"fehlt: {package}/__init__.py")

    for root, dirs, files in os.walk(stage):
        for d in dirs:
            if d in EXCLUDED_DIRS:
                problems.append(f"unerwünschtes Verzeichnis: {os.path.join(root, d)}")
        for filename in files:
            if _is_excluded(filename):
                problems.append(f"unerwünschte Datei: {os.path.join(root, filename)}")

    if problems:
        print("\nStaging fehlerhaft:")
        for problem in problems:
            print(f"  ! {problem}")
        sys.exit(1)

    print("Staging geprüft: vollständig, keine Tests/Caches/Secrets enthalten.")


if __name__ == "__main__":
    # --print-path: Gibt ausschliesslich den verwendeten Pfad aus, damit ihn ein
    # Build-Skript oder ein CI-Schritt weiterverwenden kann. Nötig, weil das
    # Staging bei blockiertem Verzeichnis ausweicht und dann nicht mehr "stage" heisst.
    quiet = "--print-path" in sys.argv
    if quiet:
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            stage = build_stage()
        print(stage)
    else:
        build_stage()
