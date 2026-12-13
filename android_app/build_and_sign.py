"""Baut, signiert und installiert die IntervalsAI Android-App.

Wesentliche Änderungen gegenüber der Vorgängerversion:

* **Release-Keystore statt Debug-Schlüssel.** Zuvor wurde mit `~/.android/debug.keystore`
  signiert (Passwort "android", Alias "androiddebugkey"). Dieser Schlüssel ist
  öffentlich bekannt — jede beliebige Person kann damit ein Update mit identischer
  Signatur bauen. Es gibt keinen stillen Rückfall darauf mehr.
* **Sauberes Staging** über `prepare_bundle.py`, statt das fertige `app.zip`
  nachträglich zu überschreiben. Damit landen keine Tests, `__pycache__`-Reste,
  doppelten ZIP-Einträge oder Zugangsdaten mehr in der APK.
* **Konfigurierbare Werkzeugpfade** über Umgebungsvariablen, statt fester Pfade
  eines einzelnen Entwicklungsrechners.

Aufruf:
    python build_and_sign.py               # bauen und signieren
    python build_and_sign.py --install      # zusätzlich per adb installieren
"""
import argparse
import io
import os
import shutil
import subprocess
import sys
import zipfile

import prepare_bundle

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STAGE_DIR = prepare_bundle.STAGE_DIR
OUTPUT_APK_DIR = os.path.join(prepare_bundle.BUILD_ROOT, "apk")
FINAL_APK = os.path.join(OUTPUT_APK_DIR, "IntervalsAI.apk")
# Das Build-Verzeichnis liegt ausserhalb des Projekts (siehe prepare_bundle._build_root).
# Die fertige APK wandert deshalb zusätzlich nach release/, damit sie beim Projekt bleibt.
RELEASE_APK = os.path.join(prepare_bundle.ROOT_DIR, "release", "IntervalsAI.apk")

APPLICATION_ID = "com.intervals.ai.intervalsai"

# Zielarchitekturen der APK. Siehe die ausführliche Begründung in build_apk().
# Über INTERVALSAI_ARCH überschreibbar, etwa "arm64-v8a,armeabi-v7a" für ein
# älteres 32-Bit-Gerät.
TARGET_ARCHS = [a.strip() for a in
                (os.environ.get("INTERVALSAI_ARCH") or "arm64-v8a").split(",") if a.strip()]

# Der Keystore liegt bewusst außerhalb des Projektverzeichnisses, damit er nicht
# versehentlich eingecheckt wird. Seit v1.3 gilt release-2026.keystore (Alias
# intervalsai, SHA-256 47:95:49:35…); das ältere release.keystore ist nicht mehr nutzbar.
DEFAULT_KEYSTORE = os.path.expanduser("~/.intervalsai/release-2026.keystore")
DEBUG_KEYSTORE_MARKERS = ("debug.keystore", "androiddebugkey")

# Schlüsselrotation (APK Signature Scheme v3): Version 1.4.1 vom 14.11.2026 ging
# versehentlich mit dem Debug-Schlüssel dieses Rechners hinaus (SHA-256 4f:67:46:8a…).
# Damit solche Installationen ohne Deinstallation (= ohne Datenverlust) Updates
# annehmen, wird mit einer Lineage „Debug → release-2026“ signiert. Die Lineage-Datei
# enthält nur öffentliche Zertifikate und Signaturen, kein Geheimnis. Der Debug-Schlüssel
# dient dabei ausschliesslich als alter Signierer, nie als alleiniger.
DEFAULT_LINEAGE = os.path.expanduser("~/.intervalsai/rotation-debug-to-2026.lineage")
OLD_SIGNER_KEYSTORE = os.path.expanduser("~/.android/debug.keystore")
OLD_SIGNER_ALIAS = "androiddebugkey"
OLD_SIGNER_PASS = "android"  # öffentlich bekanntes Standardpasswort des Debug-Keystores
PASS_ENV = "INTERVALS_KEYSTORE_PASS"


def env_path(name: str, default: str) -> str:
    return os.environ.get(name) or default


def find_tool(name: str, env_var: str, search_dirs=()) -> str:
    """Sucht ein Build-Werkzeug über Umgebungsvariable, PATH oder bekannte Orte."""
    explicit = os.environ.get(env_var)
    if explicit and os.path.exists(explicit):
        return explicit

    found = shutil.which(name)
    if found:
        return found

    for directory in search_dirs:
        candidate = os.path.join(directory, name)
        if os.path.exists(candidate):
            return candidate

    raise FileNotFoundError(
        f"'{name}' nicht gefunden. Bitte {env_var} auf den vollständigen Pfad setzen."
    )


def android_build_tools_dirs() -> list:
    sdk = env_path("ANDROID_HOME", os.path.expanduser("~/Android/sdk"))
    build_tools = os.path.join(sdk, "build-tools")
    if not os.path.isdir(build_tools):
        return []
    # Neueste Version zuerst.
    versions = sorted(os.listdir(build_tools), reverse=True)
    return [os.path.join(build_tools, v) for v in versions]


def run(cmd, **kwargs) -> None:
    """Führt ein Kommando aus und bricht bei Fehler ab.

    `check=True` und kein `shell=True`: Zuvor lief der Flet-Build ohne Fehlerprüfung
    durch, sodass ein fehlgeschlagener Build erst später an einer irreführenden
    Stelle auffiel.
    """
    print(f"  $ {' '.join(str(c) for c in cmd)}")
    subprocess.run(cmd, check=True, **kwargs)


def ensure_release_keystore() -> tuple:
    """Liefert (keystore, passwort, alias) und legt den Keystore bei Bedarf an."""
    keystore = env_path("INTERVALS_KEYSTORE", DEFAULT_KEYSTORE)
    password = os.environ.get("INTERVALS_KEYSTORE_PASS")
    alias = os.environ.get("INTERVALS_KEY_ALIAS", "intervalsai")

    if any(marker in keystore.lower() for marker in DEBUG_KEYSTORE_MARKERS):
        raise SystemExit(
            "Abbruch: INTERVALS_KEYSTORE zeigt auf den Android-Debug-Keystore.\n"
            "Dessen Schlüssel ist öffentlich bekannt und für eine Weitergabe ungeeignet."
        )

    if not password:
        raise SystemExit(
            "Abbruch: Umgebungsvariable INTERVALS_KEYSTORE_PASS ist nicht gesetzt.\n"
            "Beispiel (PowerShell):  $env:INTERVALS_KEYSTORE_PASS = '<dein-passwort>'"
        )

    if not os.path.exists(keystore):
        print(f"[Keystore] Kein Release-Keystore unter {keystore} – wird jetzt erzeugt.")
        os.makedirs(os.path.dirname(keystore), exist_ok=True)
        keytool = find_tool("keytool" + (".exe" if os.name == "nt" else ""), "KEYTOOL_PATH",
                            [os.path.join(env_path("JAVA_HOME", ""), "bin")])
        run([
            keytool, "-genkeypair", "-v",
            "-keystore", keystore,
            "-alias", alias,
            "-keyalg", "RSA", "-keysize", "4096",
            "-validity", "10950",          # 30 Jahre
            "-storepass", password,
            "-keypass", password,
            "-dname", "CN=IntervalsAI, OU=Personal, O=IntervalsAI, C=DE",
        ])
        print("\n" + "=" * 70)
        print("WICHTIG: Sichere diesen Keystore und das Passwort an einem sicheren Ort.")
        print(f"  {keystore}")
        print("Ohne ihn kannst du für bereits installierte Apps keine Updates mehr")
        print("ausliefern — Android verweigert Updates mit abweichender Signatur.")
        print("=" * 70 + "\n")

    return keystore, password, alias


def build_apk() -> str:
    """Baut die APK aus dem Staging-Verzeichnis und gibt ihren Pfad zurück.

    Der laufende Gradle-Daemon wird bewusst **nicht** beendet: Das Staging fasst
    sein Ausgabeverzeichnis nicht mehr an, und ein weiterlaufender Daemon macht
    Folge-Builds über Gradles inkrementellen Modus deutlich schneller.
    """
    print("[1/4] Stelle Python-Payload zusammen...")
    # build_stage liefert den tatsächlich verwendeten Pfad zurück — er kann von der
    # Vorgabe abweichen, wenn ein Altbestand blockiert war und ausgewichen wurde.
    stage = prepare_bundle.build_stage()

    print("\n[2/4] Erstelle Release-APK mit Flet...")
    flet = find_tool("flet" + (".exe" if os.name == "nt" else ""), "FLET_PATH")
    # --exclude build: Liegt im Projektverzeichnis bereits ein Build-Ausgabeordner,
    # packt Flet den Python-Payload unvollständig — im Ergebnis landete nur `ui/`
    # im Bundle, ohne services/, main und die gemeinsamen Module. Die App startet
    # dann nicht. Der Ordner bleibt für Gradles inkrementellen Build stehen, wird
    # aber vom Packen ausgenommen.
    #
    # --arch arm64-v8a: Ohne diese Angabe packt Flet drei Architekturen in eine
    # einzige Datei — 146 MB der 157 MB waren native Bibliotheken, dreifach.
    # Gemessen: arm64-v8a 51,3 MB, armeabi-v7a 41,9 MB (nur echte 32-Bit-Geräte),
    # x86_64 53,2 MB (ausschliesslich Emulatoren). Der eigene Code macht davon
    # 0,16 MB aus. Für die Weitergabe an Freunde genügt arm64-v8a — praktisch
    # jedes Android-Gerät seit etwa 2016. Für ein echtes 32-Bit-Gerät lässt sich
    # hier jederzeit "armeabi-v7a" ergänzen.
    run([flet, "build", "apk", "--yes", "--no-rich-output",
         "--exclude", "build",
         "--arch", *TARGET_ARCHS,
         "--project", "IntervalsAI", "--org", "com.intervals.ai"],
        cwd=stage)

    built = os.path.join(stage, "build", "apk", "app-release.apk")
    if not os.path.exists(built):
        # Je nach Flet-Version liegt das Ergebnis im Flutter-Ausgabepfad.
        fallback = os.path.join(stage, "build", "flutter", "build", "app", "outputs",
                                "flutter-apk", "app-release.apk")
        if os.path.exists(fallback):
            built = fallback
        else:
            raise SystemExit(f"Generierte APK nicht gefunden. Erwartet unter:\n  {built}\n  {fallback}")
    return built


def ensure_lineage(apksigner: str, lineage: str, new_signer: list) -> str:
    """Legt die Rotations-Lineage Debug → Release einmalig an und gibt ihren Pfad zurück."""
    if os.path.exists(lineage):
        return lineage
    if not os.path.exists(OLD_SIGNER_KEYSTORE):
        raise SystemExit(
            f"Abbruch: Für die Schlüsselrotation fehlt {OLD_SIGNER_KEYSTORE}.\n"
            "Ohne Rotation: INTERVALS_LINEAGE=none setzen (dann nehmen nur Geräte mit "
            "Release-Signatur das Update an).")
    print(f"  Lege Rotations-Lineage an: {lineage}")
    os.makedirs(os.path.dirname(lineage), exist_ok=True)
    run([apksigner, "rotate", "--out", lineage,
         "--old-signer", "--ks", OLD_SIGNER_KEYSTORE,
         "--ks-pass", f"pass:{OLD_SIGNER_PASS}", "--ks-key-alias", OLD_SIGNER_ALIAS,
         "--new-signer", *new_signer])
    return lineage


def sign_apk(unsigned_apk: str) -> str:
    print("\n[4/4] Signiere APK mit dem Release-Keystore...")
    keystore, password, alias = ensure_release_keystore()

    build_tools = android_build_tools_dirs()
    zipalign = find_tool("zipalign" + (".exe" if os.name == "nt" else ""), "ZIPALIGN_PATH", build_tools)
    apksigner_name = "apksigner.bat" if os.name == "nt" else "apksigner"
    apksigner = find_tool(apksigner_name, "APKSIGNER_PATH", build_tools)

    os.makedirs(OUTPUT_APK_DIR, exist_ok=True)
    aligned = os.path.join(OUTPUT_APK_DIR, "aligned.apk")

    for path in (aligned, FINAL_APK):
        if os.path.exists(path):
            os.remove(path)

    run([zipalign, "-p", "4", unsigned_apk, aligned], stdout=subprocess.DEVNULL)
    # Passwort nur über die Umgebung an apksigner, nicht als Argument (Prozessliste).
    new_signer = ["--ks", keystore,
                  "--ks-pass", f"env:{PASS_ENV}",
                  "--key-pass", f"env:{PASS_ENV}",
                  "--ks-key-alias", alias]
    lineage = env_path("INTERVALS_LINEAGE", DEFAULT_LINEAGE)
    if lineage and lineage.lower() != "none":
        lineage = ensure_lineage(apksigner, lineage, new_signer)
        print(f"  Schlüsselrotation: {os.path.basename(OLD_SIGNER_KEYSTORE)} → "
              f"{os.path.basename(keystore)} (Lineage {lineage})")
        run([apksigner, "sign",
             "--ks", OLD_SIGNER_KEYSTORE,
             "--ks-pass", f"pass:{OLD_SIGNER_PASS}",
             "--ks-key-alias", OLD_SIGNER_ALIAS,
             "--next-signer", *new_signer,
             "--lineage", lineage,
             "--out", FINAL_APK,
             aligned])
    else:
        run([apksigner, "sign", *new_signer, "--out", FINAL_APK, aligned])

    os.remove(aligned)
    return FINAL_APK


def verify_payload(apk_path: str) -> None:
    """Prüft, was tatsächlich in der APK gelandet ist."""
    print("\n[3/4] Prüfe Python-Payload der APK...")
    problems = []

    with zipfile.ZipFile(apk_path) as apk:
        with apk.open("assets/app.zip") as raw:
            payload = io.BytesIO(raw.read())

    with zipfile.ZipFile(payload) as bundle:
        names = bundle.namelist()

    # Flet kompiliert die App standardmässig zu .pyc. Beide Formen zählen als
    # vorhanden — entscheidend ist das Modul, nicht seine Dateiendung.
    modules = {os.path.splitext(os.path.basename(n))[0] for n in names}
    for required in ("intervals_analysis", "app_paths", "secure_store", "main", "config"):
        if required not in modules:
            problems.append(f"fehlt im Bundle: {required}")

    for name in names:
        base = os.path.basename(name)
        if base.startswith("test_") or base == "client_secrets.json":
            problems.append(f"gehört nicht ins Bundle: {name}")

    duplicates = {n for n in names if names.count(n) > 1}
    if duplicates:
        problems.append(f"doppelte Einträge: {sorted(duplicates)}")

    if problems:
        print("  Probleme gefunden:")
        for problem in problems:
            print(f"   ! {problem}")
        sys.exit(1)

    code_files = sorted(n for n in names if n.endswith((".py", ".pyc")))
    compiled = sum(1 for n in code_files if n.endswith(".pyc"))
    print(f"  {len(code_files)} Module ({compiled} kompiliert), keine Tests, "
          f"keine Zugangsdaten, keine Dubletten.")
    print(f"  APK-Grösse: {os.path.getsize(apk_path) / 1024 / 1024:.1f} MB")


def install(apk_path: str) -> None:
    print("\n[+] Installiere auf verbundenem Gerät...")
    adb = find_tool("adb" + (".exe" if os.name == "nt" else ""), "ADB_PATH",
                    [os.path.join(env_path("ANDROID_HOME", ""), "platform-tools")])
    run([adb, "install", "-r", apk_path])
    run([adb, "shell", "monkey", "-p", APPLICATION_ID,
         "-c", "android.intent.category.LAUNCHER", "1"])


def main() -> None:
    parser = argparse.ArgumentParser(description="Baut und signiert die IntervalsAI-APK.")
    parser.add_argument("--install", action="store_true",
                        help="APK nach dem Bau per adb installieren und starten")
    args = parser.parse_args()

    unsigned = build_apk()
    # Vor dem Signieren prüfen: Ein unvollständiges Bundle darf gar nicht erst
    # signiert und ausgeliefert werden — es startet auf dem Gerät nicht.
    verify_payload(unsigned)
    final = sign_apk(unsigned)
    os.makedirs(os.path.dirname(RELEASE_APK), exist_ok=True)
    shutil.copy2(final, RELEASE_APK)
    final = RELEASE_APK

    if args.install:
        install(final)

    print(f"\nFertig: {final}")


if __name__ == "__main__":
    main()
