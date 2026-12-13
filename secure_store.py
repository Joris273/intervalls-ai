"""Gemeinsame Schlüsselverwaltung für die verschlüsselte Konfiguration.

Wird von der Desktop- und der Android-Version genutzt, damit die Krypto-Logik nur
an einer Stelle existiert.

Zuvor leiteten beide Versionen ihren Fernet-Schlüssel aus Hardware-Merkmalen ab
(`platform.node()`, `platform.processor()`, `platform.machine()`). Das hatte zwei
Nachteile: Auf Android sind diese Werte über alle Geräte hinweg praktisch konstant,
der Schlüssel war also global vorhersagbar und die Verschlüsselung damit reine
Verschleierung. Und auf dem Desktop führte ein Hardware-Wechsel dazu, dass die
gespeicherte Konfiguration nicht mehr lesbar war.

Jetzt wird pro Installation ein Zufallsschlüssel erzeugt und lokal abgelegt. Die
abgeleiteten Alt-Schlüssel bleiben als reiner Lesepfad erhalten, damit bestehende
Installationen ihre Daten beim ersten Start übernehmen können.
"""
import base64
import hashlib
import os
import platform

from cryptography.fernet import Fernet

KEY_FILE_NAME = ".crypto_key"


def legacy_keys() -> list:
    """Die historisch aus Hardware-Merkmalen abgeleiteten Schlüssel (nur zum Lesen).

    Enthält beide Varianten, weil Desktop- und Android-Version die Merkmale
    unterschiedlich kombiniert haben.
    """
    try:
        variants = [
            platform.node() + platform.processor() + platform.machine(),  # Android
            platform.node() + platform.processor(),                        # Desktop
        ]
    except Exception:
        variants = []

    variants.append("android_intervals_fallback_secure_salt_2026")

    keys = []
    for id_str in variants:
        if id_str:
            keys.append(base64.urlsafe_b64encode(hashlib.sha256(id_str.encode("utf-8")).digest()))
    return keys


def load_or_create_key(data_dir: str, on_error=None) -> bytes:
    """Liest den Installationsschlüssel aus `data_dir` oder erzeugt ihn beim ersten Aufruf."""
    key_file = os.path.join(data_dir, KEY_FILE_NAME)

    if os.path.exists(key_file):
        try:
            with open(key_file, "rb") as f:
                key = f.read().strip()
            if key:
                return key
        except Exception as ex:
            if on_error:
                on_error(f"Schlüsseldatei nicht lesbar: {ex}")

    key = Fernet.generate_key()
    try:
        os.makedirs(data_dir, exist_ok=True)
        with open(key_file, "wb") as f:
            f.write(key)
        if os.name != "nt":
            # Auf Android/Unix Leserechte auf den Eigentümer beschränken. Unter Windows
            # liegt die Datei bereits im benutzereigenen %APPDATA%.
            os.chmod(key_file, 0o600)
    except Exception as ex:
        if on_error:
            on_error(f"Schlüsseldatei nicht schreibbar: {ex}")

    return key


def decrypt_with_migration(encrypted: bytes, current_key: bytes):
    """Entschlüsselt Daten und versucht bei Fehlschlag die Alt-Schlüssel.

    Gibt (klartext_bytes, muss_neu_verschluesselt_werden) zurück.
    Wirft ValueError, wenn kein Schlüssel passt.
    """
    try:
        return Fernet(current_key).decrypt(encrypted), False
    except Exception:
        pass

    for key in legacy_keys():
        try:
            return Fernet(key).decrypt(encrypted), True
        except Exception:
            continue

    raise ValueError("Kein passender Schlüssel für die gespeicherten Daten gefunden.")
