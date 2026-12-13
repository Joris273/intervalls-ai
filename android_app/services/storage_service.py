"""Verschlüsselter Speicher für Einstellungen, API-Keys und Historien-Cache.

Zwei frühere Schwächen sind hier behoben:

1. **Speicherort.** Konfiguration und Cache lagen im App-Bundle-Verzeichnis. Dieses
   wird auf Android bei jedem App-Update neu entpackt — der Historien-Cache ging
   dabei jedes Mal verloren. Beides liegt jetzt im persistenten Datenverzeichnis
   (`app_paths.app_data_dir()`); Altbestände werden einmalig migriert.

2. **Schlüsselerzeugung.** Der Fernet-Schlüssel wurde aus `platform.node()`,
   `platform.processor()` und `platform.machine()` abgeleitet. Auf Android sind
   diese Werte über alle Geräte hinweg praktisch konstant, der Schlüssel war damit
   global vorhersagbar und die Verschlüsselung reine Verschleierung. Jetzt wird pro
   Installation ein Zufallsschlüssel erzeugt und app-privat abgelegt. Der alte,
   abgeleitete Schlüssel bleibt als Lesepfad erhalten, damit bestehende
   Installationen ihre Daten behalten.

Fehler beim Schreiben werden nicht mehr verschluckt, sondern über `on_error`
gemeldet — stiller Datenverlust ist schlimmer als eine sichtbare Fehlermeldung.

Datenerhalt (seit 1.5.0):

- Vor jedem Schreiben wird die bisherige Datei als `.bak` gesichert. Ist die
  Hauptdatei später nicht lesbar, wird aus `.bak` gelesen.
- Eine nicht lesbare Datei wird nie überschrieben, bevor eine Kopie als
  `.corrupt-<Zeit>` angelegt ist. Gelingt die Kopie nicht, wird das Schreiben
  verweigert. Früher genügte ein einziger Entschlüsselungsfehler, und das nächste
  Speichern ersetzte API-Key und Drive-Anmeldung durch Standardwerte.
- Schreibvorgänge laufen unter einer Sperre (UI und Hintergrundaufgaben).
"""
import os
import sys
import json
import shutil
import threading
import time

from cryptography.fernet import Fernet

from config import DEFAULT_CONFIG, CACHE_FILE_NAME, SECURE_CONFIG_FILE

try:
    import app_paths
    import secure_store
    from app_log import debug_log
except ImportError:  # Entwicklungsmodus am PC: Module liegen im Elternverzeichnis
    PARENT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
    if PARENT_DIR not in sys.path:
        sys.path.insert(0, PARENT_DIR)
    import app_paths
    import secure_store
    from app_log import debug_log

# Schlüsselname im client_storage. Dort überlebt der Schlüssel App-Updates, bei denen
# das Bundle-Verzeichnis neu entpackt wird.
CRYPTO_KEY_STORAGE_NAME = "intervals_crypto_key"


class StorageService:
    def __init__(self, page=None, base_dir=None, on_error=None):
        self.page = page
        self.on_error = on_error

        # base_dir bleibt als Testeinstiegspunkt erhalten; im Normalbetrieb wird das
        # persistente Datenverzeichnis der Plattform verwendet.
        self.base_dir = base_dir or app_paths.app_data_dir()
        os.makedirs(self.base_dir, exist_ok=True)

        self.secure_config_file = os.path.join(self.base_dir, SECURE_CONFIG_FILE)
        self.local_cache_file = os.path.join(self.base_dir, CACHE_FILE_NAME)
        self._fernet = None
        self._lock = threading.RLock()
        # True, solange eine vorhandene Konfigurationsdatei nicht lesbar war und
        # noch keine Sicherungskopie davon existiert: dann wird nicht geschrieben.
        self._config_write_blocked = False
        self._config_main_unreadable = False
        self._cache_write_blocked = False
        self._migrate_legacy_locations()

    # --- Fehlerausgabe ---

    def _report(self, message: str) -> None:
        """Meldet einen Speicherfehler nach oben statt ihn zu verschlucken."""
        debug_log(f"[StorageService] {message}")
        if self.on_error:
            try:
                self.on_error(message)
            except Exception:
                pass

    # --- Migration alter Ablageorte ---

    def _migrate_legacy_locations(self) -> None:
        """Holt Konfiguration und Cache aus früheren Ablageorten ins Datenverzeichnis."""
        app_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        legacy_dirs = [app_dir, os.getcwd()]
        for filename in (SECURE_CONFIG_FILE, CACHE_FILE_NAME, "mobile_settings.json"):
            try:
                app_paths.migrate_legacy_file(filename, legacy_dirs, target_dir=self.base_dir)
            except Exception as ex:
                self._report(f"Migration von {filename} übersprungen: {ex}")

    # --- Schlüsselverwaltung ---

    def _load_or_create_key(self) -> bytes:
        """Liefert den Installationsschlüssel und erzeugt ihn beim ersten Aufruf."""
        # client_storage zuerst: dort überlebt der Schlüssel ein App-Update, bei dem
        # das Bundle-Verzeichnis neu entpackt wird.
        if self._client_storage_available():
            try:
                stored = self.page.client_storage.get(CRYPTO_KEY_STORAGE_NAME)
                if stored:
                    return stored.encode("utf-8") if isinstance(stored, str) else stored
            except Exception:
                pass

        key = secure_store.load_or_create_key(self.base_dir, on_error=self._report)
        self._mirror_key_to_client_storage(key)
        return key

    def _mirror_key_to_client_storage(self, key: bytes) -> None:
        if self._client_storage_available():
            try:
                self.page.client_storage.set(CRYPTO_KEY_STORAGE_NAME, key.decode("utf-8"))
            except Exception:
                pass

    def _client_storage_available(self) -> bool:
        return bool(self.page and getattr(self.page, "client_storage", None))

    def _get_fernet(self) -> Fernet:
        if self._fernet is None:
            self._fernet = Fernet(self._load_or_create_key())
        return self._fernet

    # --- Öffentliche API ---

    def get(self, key: str, default=None):
        """Liest einen Wert (bevorzugt aus client_storage, sonst aus der Datei)."""
        if default is None:
            default = DEFAULT_CONFIG.get(key)

        if self._client_storage_available():
            try:
                val = self.page.client_storage.get(f"intervals_{key}")
                if val is not None:
                    return val
            except Exception:
                pass

        return self._read_encrypted_config().get(key, default)

    def set(self, key: str, value) -> None:
        if self._client_storage_available():
            try:
                self.page.client_storage.set(f"intervals_{key}", value)
            except Exception as ex:
                self._report(f"client_storage nicht beschreibbar: {ex}")

        with self._lock:
            data = self._read_encrypted_config()
            data[key] = value
            self._write_encrypted_config(data)

    def get_all(self) -> dict:
        res = dict(DEFAULT_CONFIG)
        secure_data = self._read_encrypted_config()
        res.update(secure_data)

        if self._client_storage_available():
            all_keys = set(DEFAULT_CONFIG.keys()) | set(secure_data.keys()) | {"athlete_id", "athlete_name", "api_key"}
            for k in all_keys:
                try:
                    val = self.page.client_storage.get(f"intervals_{k}")
                    if val is not None:
                        res[k] = val
                except Exception:
                    pass
        return res

    def save_all(self, config_dict: dict) -> bool:
        with self._lock:
            data = self._read_encrypted_config()
            data.update(config_dict)
            ok = self._write_encrypted_config(data)

        client_ok = False
        if self._client_storage_available():
            client_ok = True
            for k, v in config_dict.items():
                try:
                    self.page.client_storage.set(f"intervals_{k}", v)
                except Exception as ex:
                    client_ok = False
                    self._report(f"'{k}' konnte nicht gespeichert werden: {ex}")
        # Auf Android liest get() zuerst aus client_storage: dort gespeichert zählt.
        return bool(ok or client_ok)

    # --- Sicherungen ---

    def _preserve_unreadable(self, path: str, move: bool = False):
        """Legt eine nicht lesbare Datei als `<name>.corrupt-<Zeit>` ab.

        Gibt den neuen Pfad zurück oder None, wenn das nicht gelang. Mit move=True
        wird die Datei verschoben (Cache), sonst kopiert (Konfiguration).
        """
        target = f"{path}.corrupt-{time.strftime('%Y%m%d-%H%M%S')}"
        try:
            if move:
                os.replace(path, target)
            else:
                shutil.copy2(path, target)
            debug_log(f"[StorageService] Nicht lesbare Datei gesichert: {target}")
            return target
        except Exception as ex:
            debug_log(f"[StorageService] Sicherung von {path} fehlgeschlagen: {ex}")
            return None

    @staticmethod
    def _backup_before_write(path: str) -> None:
        """Kopiert die bisherige (lesbare) Fassung nach `<name>.bak`."""
        if os.path.exists(path):
            try:
                shutil.copy2(path, path + ".bak")
            except Exception as ex:
                debug_log(f"[StorageService] Sicherung {path}.bak nicht möglich: {ex}")

    # --- Ver- und Entschlüsselung ---

    def _candidate_keys(self) -> list:
        """Aktueller Schlüssel, dazu der Schlüssel aus der Datei, falls er abweicht."""
        keys = [self._load_or_create_key()]
        key_file = os.path.join(self.base_dir, secure_store.KEY_FILE_NAME)
        try:
            if os.path.exists(key_file):
                with open(key_file, "rb") as f:
                    file_key = f.read().strip()
                if file_key and file_key not in keys:
                    keys.append(file_key)
        except Exception:
            pass
        return keys

    def _decrypt_config_file(self, path: str):
        """Liefert (daten, neu_verschluesseln) oder wirft eine Ausnahme."""
        with open(path, "rb") as f:
            encrypted = f.read()
        if not encrypted:
            raise ValueError("Datei ist leer")
        keys = self._candidate_keys()
        last_error = None
        for index, key in enumerate(keys):
            try:
                plain, needs_rewrite = secure_store.decrypt_with_migration(encrypted, key)
            except Exception as ex:
                last_error = ex
                continue
            data = json.loads(plain.decode("utf-8"))
            if not isinstance(data, dict):
                raise ValueError("unerwartetes Format")
            return data, needs_rewrite or index > 0
        raise last_error or ValueError("nicht entschlüsselbar")

    def _read_encrypted_config(self) -> dict:
        with self._lock:
            return self._read_encrypted_config_locked()

    def _read_encrypted_config_locked(self) -> dict:
        if os.path.exists(self.secure_config_file) and os.path.getsize(self.secure_config_file) > 0:
            try:
                data, needs_rewrite = self._decrypt_config_file(self.secure_config_file)
            except Exception as ex:
                return self._recover_config(ex)
            self._config_main_unreadable = False
            self._config_write_blocked = False
            if needs_rewrite:
                # Altbestand mit abgeleitetem Schlüssel: einmalig umschlüsseln.
                debug_log("[StorageService] Alte Konfiguration erkannt, wird neu verschlüsselt.")
                self._write_encrypted_config(data)
            return data

        # Fallback auf Legacy-JSON
        legacy_json = os.path.join(self.base_dir, "mobile_settings.json")
        if os.path.exists(legacy_json):
            try:
                with open(legacy_json, "r", encoding="utf-8") as f:
                    data = json.load(f)
                self._write_encrypted_config(data)
                return data
            except Exception as ex:
                self._report(f"Legacy-Einstellungen nicht lesbar: {ex}")

        return {}

    def _recover_config(self, error) -> dict:
        """Hauptdatei nicht lesbar: sichern, aus `.bak` lesen, sonst Standardwerte.

        Geschrieben wird danach nur, wenn eine Kopie der unlesbaren Datei existiert.
        """
        first_time = not self._config_main_unreadable
        self._config_main_unreadable = True

        if first_time:
            preserved = self._preserve_unreadable(self.secure_config_file)
            self._config_write_blocked = preserved is None

        bak = self.secure_config_file + ".bak"
        if os.path.exists(bak):
            try:
                data, _ = self._decrypt_config_file(bak)
            except Exception:
                data = None
            if data is not None:
                if first_time:
                    self._report(
                        "Gespeicherte Einstellungen waren nicht lesbar; die letzte "
                        "Sicherung wurde geladen.")
                return data

        if first_time:
            if self._config_write_blocked:
                self._report(
                    f"Gespeicherte Einstellungen nicht lesbar ({error}). Zum Schutz der "
                    "Datei wird nichts gespeichert, bis die App neu gestartet ist.")
            else:
                self._report(
                    f"Gespeicherte Einstellungen nicht lesbar ({error}). Standardwerte "
                    "sind aktiv; die alte Datei ist als Kopie aufbewahrt.")
        return {}

    def _write_encrypted_config(self, data: dict) -> bool:
        with self._lock:
            if self._config_write_blocked:
                self._report("Einstellungen nicht gespeichert: die vorhandene Datei ist "
                             "nicht lesbar und konnte nicht gesichert werden.")
                return False
            tmp_file = self.secure_config_file + ".tmp"
            try:
                encrypted = self._get_fernet().encrypt(json.dumps(data, ensure_ascii=False).encode("utf-8"))
                with open(tmp_file, "wb") as f:
                    f.write(encrypted)
                if not self._config_main_unreadable:
                    # Nur eine lesbare Fassung wird zur Sicherung; eine defekte
                    # Hauptdatei liegt bereits als .corrupt-Kopie vor.
                    self._backup_before_write(self.secure_config_file)
                os.replace(tmp_file, self.secure_config_file)
                self._config_main_unreadable = False
                return True
            except Exception as ex:
                self._report(f"Einstellungen konnten nicht gespeichert werden: {ex}")
                if os.path.exists(tmp_file):
                    try:
                        os.remove(tmp_file)
                    except Exception:
                        pass
                return False

    # --- Historien-Cache ---

    @staticmethod
    def _read_cache_file(path: str) -> dict:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and isinstance(data.get("activities"), list):
            return data
        raise ValueError("unerwartetes Format")

    def load_cache(self) -> dict:
        with self._lock:
            data = None
            if os.path.exists(self.local_cache_file):
                try:
                    data = self._read_cache_file(self.local_cache_file)
                except Exception as ex:
                    data = self._recover_cache(ex)
            if data is None:
                return {"activities": []}
            self._migrate_cache(data)
            return data

    def _recover_cache(self, error):
        """Defekter Cache: beiseitelegen und die letzte Sicherung laden."""
        preserved = self._preserve_unreadable(self.local_cache_file, move=True)
        if preserved is None:
            # Datei liegt noch am alten Platz: nicht überschreiben.
            self._cache_write_blocked = True
        bak = self.local_cache_file + ".bak"
        if os.path.exists(bak):
            try:
                data = self._read_cache_file(bak)
            except Exception:
                data = None
            if data is not None:
                self._report(f"Historien-Cache war nicht lesbar ({error}); die letzte "
                             "Sicherung wurde geladen.")
                return data
        if self._cache_write_blocked:
            self._report(f"Historien-Cache nicht lesbar ({error}). Zum Schutz der Datei "
                         "wird er bis zum Neustart nicht überschrieben.")
        else:
            self._report(f"Historien-Cache nicht lesbar ({error}). Er wird neu aufgebaut; "
                         "die alte Datei ist aufbewahrt.")
        return None

    def _migrate_cache(self, data: dict) -> None:
        """Hebt ältere Cache-Fassungen einmalig auf das aktuelle Format."""
        try:
            import export_support
            if not export_support.migrate_cache(data):
                return
        except Exception as ex:
            self._report(f"Cache-Anpassung übersprungen: {ex}")
            return
        # Fassung vor der Anpassung einmalig aufbewahren.
        pre = self.local_cache_file + ".pre-v{}".format(export_support.CACHE_SCHEMA_VERSION)
        if os.path.exists(self.local_cache_file) and not os.path.exists(pre):
            try:
                shutil.copy2(self.local_cache_file, pre)
            except Exception as ex:
                debug_log(f"[StorageService] Kopie vor Cache-Anpassung nicht möglich: {ex}")
        self.save_cache(data)

    def save_cache(self, data: dict) -> bool:
        with self._lock:
            if self._cache_write_blocked:
                self._report("Historien-Cache nicht gespeichert: die vorhandene Datei ist "
                             "nicht lesbar und konnte nicht gesichert werden.")
                return False
            tmp = self.local_cache_file + ".tmp"
            try:
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(data, f, ensure_ascii=False)
                self._backup_before_write(self.local_cache_file)
                os.replace(tmp, self.local_cache_file)
                return True
            except Exception as ex:
                self._report(f"Historien-Cache konnte nicht gespeichert werden: {ex}")
                if os.path.exists(tmp):
                    try:
                        os.remove(tmp)
                    except Exception:
                        pass
                return False

    def clear_cache(self) -> bool:
        if os.path.exists(self.local_cache_file):
            try:
                os.remove(self.local_cache_file)
                return True
            except Exception as ex:
                self._report(f"Cache konnte nicht gelöscht werden: {ex}")
                return False
        return False
