"""Google-Drive-Anbindung für die Ablage der KI-Dossiers (NotebookLM).

Nutzt direkte HTTPS-Aufrufe statt der schweren Google-SDKs.

Zugangsdaten (client_id / client_secret): Seit 1.5.1 kann der Build einen OAuth-Client
vom Typ „Desktop-App“ mitbringen (`oauth_builtin`, von prepare_bundle.py erzeugt, nie im
Repository). Google stuft Client-ID und -Secret installierter Apps nicht als geheim ein;
geschützt wird über PKCE und die eigene Anmeldung jeder Person. Wer eigene Zugangsdaten
aus der Google Cloud Console hinterlegt, hat Vorrang vor dem eingebauten Client.
"""
import json
import time
import urllib.parse

import requests

from config import GDRIVE_SCOPES, GDRIVE_DEFAULT_FOLDER_NAME
from services.oauth_pkce import LoopbackAuthFlow, RefreshTokenExpiredError, refresh_access_token

DRIVE_FILES_ENDPOINT = "https://www.googleapis.com/drive/v3/files"
DRIVE_UPLOAD_ENDPOINT = "https://www.googleapis.com/upload/drive/v3/files"

REQUEST_TIMEOUT = 15
UPLOAD_TIMEOUT = 60
MAX_RETRIES = 3

# Sicherheitsabstand, bevor ein Token als abgelaufen gilt.
TOKEN_EXPIRY_MARGIN_SECONDS = 60

# Speicherschlüssel für die gemerkten Drive-IDs von Ordner und Exportdateien.
# Damit wird eine einmal angelegte Datei immer direkt über ihre ID aktualisiert:
# Die in Gemini Notebook verknüpfte Quelle bleibt dieselbe, auch wenn die
# Namenssuche einmal scheitert oder (Drive ist eventual consistent) eine frisch
# angelegte Datei noch nicht findet.
FILE_IDS_STORAGE_KEY = "gdrive_file_ids"

# Vermerk im gespeicherten Token: Google hat das Refresh-Token abgelehnt.
TOKEN_EXPIRED_MARK = "refresh_rejected"


class GDriveError(Exception):
    """Drive-Fehler mit einer für Endnutzer verständlichen Meldung."""


def builtin_credentials() -> tuple:
    """Der beim Build eingebaute OAuth-Client oder (None, None)."""
    try:
        import oauth_builtin
    except ImportError:
        return None, None
    client_id = getattr(oauth_builtin, "CLIENT_ID", None)
    client_secret = getattr(oauth_builtin, "CLIENT_SECRET", None)
    if client_id and client_secret:
        return client_id, client_secret
    return None, None


def escape_query_value(value: str) -> str:
    """Maskiert Sonderzeichen für die Drive-Suchsyntax.

    Der Ordnername ist ein freies Eingabefeld. Ein Apostroph darin (etwa
    "Jan's Training") hat die Abfrage zuvor zerbrochen.
    """
    return str(value).replace("\\", "\\\\").replace("'", "\\'")


class GDriveSyncService:
    def __init__(self, storage_service=None):
        self.storage = storage_service
        self._session = requests.Session()

    # --- Zugangsdaten ---

    def get_credentials(self) -> tuple:
        """OAuth-Zugangsdaten: eigene hinterlegte zuerst, sonst der eingebaute Client.

        Gibt (client_id, client_secret) zurück; (None, None), wenn es keine gibt.
        """
        own = self._stored_credentials()
        if own[0]:
            return own
        return builtin_credentials()

    def _stored_credentials(self) -> tuple:
        if not self.storage:
            return None, None

        raw = self.storage.get("client_secrets_json", None)
        if not raw:
            return None, None

        try:
            cfg = json.loads(raw) if isinstance(raw, str) else raw
            section = cfg.get("installed") or cfg.get("web") or {}
            return section.get("client_id"), section.get("client_secret")
        except Exception:
            return None, None

    def uses_builtin_credentials(self) -> bool:
        """True, wenn keine eigenen Zugangsdaten hinterlegt sind und der Build welche mitbringt."""
        return not self._stored_credentials()[0] and bool(builtin_credentials()[0])

    def has_credentials(self) -> bool:
        return bool(self.get_credentials()[0])

    def save_credentials(self, client_id: str, client_secret: str = None) -> None:
        """Speichert die Google-Zugangsdaten.

        Nimmt zwei Formen entgegen, weil beide im Alltag vorkommen:

        * **Client-ID und Secret einzeln** — so zeigt die Google Cloud Console sie an,
          und so lassen sie sich auf dem Smartphone überhaupt eingeben. Eine
          400 Zeichen lange JSON-Datei auf einer Handytastatur zu erfassen ist
          keine zumutbare Bedienung.
        * **Komplette client_secrets.json** — am Rechner der bequemere Weg; wird
          erkannt, wenn im ersten Feld JSON steht.
        """
        text = (client_id or "").strip()
        if not text:
            raise GDriveError("Bitte die Client-ID eintragen.")

        if text.startswith("{"):
            try:
                cfg = json.loads(text)
            except Exception as ex:
                raise GDriveError(f"Das sieht nach JSON aus, ist aber keines: {ex}")
            section = cfg.get("installed") or cfg.get("web") or {}
            client_id = (section.get("client_id") or "").strip()
            client_secret = (section.get("client_secret") or "").strip()
        else:
            client_id, client_secret = text, (client_secret or "").strip()

        if not client_id:
            raise GDriveError("Es fehlt die Client-ID.")
        if not client_id.endswith(".apps.googleusercontent.com"):
            raise GDriveError(
                "Die Client-ID sieht nicht wie eine Google-Client-ID aus — sie endet "
                "normalerweise auf '.apps.googleusercontent.com'."
            )
        if not client_secret:
            raise GDriveError(
                "Es fehlt das Client-Secret. Bei einer OAuth-Client-ID vom Typ "
                "'Desktop-App' steht es in der Cloud Console direkt neben der ID."
            )

        previous_id = self.get_credentials()[0]
        self.storage.set("client_secrets_json", json.dumps(
            {"installed": {"client_id": client_id, "client_secret": client_secret}}))
        # Ein Token gehört zu dem Client, der es ausgestellt hat; mit einem anderen
        # Client lässt es sich nicht erneuern. Bei einem Wechsel also neu anmelden.
        if previous_id and previous_id != client_id:
            self.disconnect()

    # --- Authentifizierungsstatus ---

    def is_authenticated(self) -> bool:
        token_info = self._load_token()
        if token_info and isinstance(token_info, dict):
            if token_info.get(TOKEN_EXPIRED_MARK):
                return False
            return bool(token_info.get("access_token") or token_info.get("refresh_token"))
        return False

    def is_login_expired(self) -> bool:
        """True, wenn Google die gespeicherte Anmeldung abgelehnt hat."""
        token_info = self._load_token()
        return bool(isinstance(token_info, dict) and token_info.get(TOKEN_EXPIRED_MARK))

    def _load_token(self):
        if not self.storage:
            return None
        raw = self.storage.get("gdrive_token_json", None)
        if not raw:
            return None
        if isinstance(raw, dict):
            return raw
        try:
            return json.loads(raw)
        except Exception:
            return None

    def _save_token(self, token_info: dict) -> None:
        if self.storage and token_info:
            self.storage.set("gdrive_token_json", token_info)

    def disconnect(self) -> None:
        if self.storage:
            self.storage.set("gdrive_token_json", None)

    # --- Anmeldung ---

    def begin_auth(self) -> LoopbackAuthFlow:
        """Startet den Loopback-Flow und liefert das Flow-Objekt zurück."""
        client_id, client_secret = self.get_credentials()
        if not client_id:
            raise GDriveError(
                "Es sind keine Google-Zugangsdaten hinterlegt. Bitte in den Einstellungen "
                "die client_secrets.json aus der Google Cloud Console einfügen."
            )
        return LoopbackAuthFlow(client_id, client_secret, GDRIVE_SCOPES)

    def complete_auth(self, flow: LoopbackAuthFlow, log_cb=None) -> bool:
        """Wartet auf die Browser-Rückleitung und speichert das Token."""
        try:
            code = flow.wait_for_code()
            # Den lokalen Server sofort schliessen: Er hat seinen Zweck erfüllt, und
            # der Port soll nicht länger belegt bleiben als nötig.
            flow.close()

            if log_cb:
                log_cb("Anmeldung bestätigt. Tausche den Code gegen ein Token...")
            token_info = flow.exchange(code, log_cb=log_cb)

            token_info["expiry_time"] = time.time() + token_info.get("expires_in", 3600)
            self._save_token(token_info)
            if log_cb:
                log_cb("✓ Google Drive verbunden.")
            return True
        finally:
            flow.close()

    def _refresh_token(self, token_info: dict = None) -> str:
        """Erzwingt die Erneuerung des Access-Tokens über das Refresh-Token."""
        if token_info is None:
            token_info = self._load_token()
        if not token_info:
            raise GDriveError("Google Drive ist nicht verbunden.")

        refresh_token = token_info.get("refresh_token", "")
        if not refresh_token:
            raise GDriveError("Die Google-Anmeldung ist abgelaufen. Bitte neu verbinden.")

        client_id, client_secret = self.get_credentials()
        try:
            new_info = refresh_access_token(client_id, client_secret, refresh_token)
        except RefreshTokenExpiredError as ex:
            # Status nicht länger als „verbunden“ melden. Das Token bleibt gespeichert
            # (nur markiert), bis neu verbunden wird.
            token_info[TOKEN_EXPIRED_MARK] = True
            self._save_token(token_info)
            raise GDriveError(str(ex))
        except Exception as ex:
            raise GDriveError(f"Google-Anmeldung konnte nicht erneuert werden: {ex}")

        token_info["access_token"] = new_info.get("access_token")
        token_info["expiry_time"] = time.time() + new_info.get("expires_in", 3600)
        if "refresh_token" in new_info:
            token_info["refresh_token"] = new_info["refresh_token"]
        self._save_token(token_info)
        return token_info["access_token"]

    def _access_token(self) -> str:
        """Liefert ein gültiges Access-Token und erneuert es bei Bedarf."""
        token_info = self._load_token()
        if not token_info:
            raise GDriveError("Google Drive ist nicht verbunden.")
        if token_info.get(TOKEN_EXPIRED_MARK):
            raise GDriveError("Die Google-Anmeldung ist abgelaufen oder wurde widerrufen. "
                              "Bitte in den Einstellungen Google Drive neu verbinden.")

        access_token = token_info.get("access_token", "")
        expiry = token_info.get("expiry_time", 0)

        if access_token and time.time() < (expiry - TOKEN_EXPIRY_MARGIN_SECONDS):
            return access_token

        return self._refresh_token(token_info)

    # --- HTTP mit Retry ---

    def _request(self, method: str, url: str, *, timeout=REQUEST_TIMEOUT, **kwargs):
        """Führt einen Drive-Aufruf mit Retry bei Rate-Limits, Serverfehlern und 401-Token-Ablauf durch."""
        headers = dict(kwargs.pop("headers", {}) or {})
        headers["Authorization"] = f"Bearer {self._access_token()}"

        last_error = None
        refreshed_on_401 = False
        for attempt in range(MAX_RETRIES):
            try:
                resp = self._session.request(method, url, headers=headers, timeout=timeout, **kwargs)
            except requests.exceptions.RequestException as ex:
                last_error = ex
                if attempt == MAX_RETRIES - 1:
                    break
                time.sleep(2 * (attempt + 1))
                continue

            if resp.status_code == 401 and not refreshed_on_401:
                refreshed_on_401 = True
                headers["Authorization"] = f"Bearer {self._refresh_token()}"
                continue

            if resp.status_code in (429, 500, 502, 503, 504) and attempt < MAX_RETRIES - 1:
                time.sleep(2 * (attempt + 1))
                continue
            return resp

        raise GDriveError(f"Google Drive nicht erreichbar: {last_error}")

    # --- Gemerkte Drive-IDs ---

    def _known_ids(self) -> dict:
        if not self.storage:
            return {}
        raw = self.storage.get(FILE_IDS_STORAGE_KEY, None)
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except Exception:
                return {}
        return dict(raw) if isinstance(raw, dict) else {}

    def _remember_id(self, key: str, file_id: str) -> None:
        if not self.storage or not file_id:
            return
        ids = self._known_ids()
        if ids.get(key) == file_id:
            return
        ids[key] = file_id
        try:
            self.storage.set(FILE_IDS_STORAGE_KEY, ids)
        except Exception:
            pass

    def _forget_id(self, key: str) -> None:
        ids = self._known_ids()
        if key in ids and self.storage:
            ids.pop(key, None)
            try:
                self.storage.set(FILE_IDS_STORAGE_KEY, ids)
            except Exception:
                pass

    @staticmethod
    def _short(resp) -> str:
        try:
            return f"HTTP {resp.status_code}: {resp.text[:200]}"
        except Exception:
            return "unbekannte Antwort"

    # --- Ordner & Dateien ---

    def _folder_is_live(self, folder_id: str) -> bool:
        """Prüft eine gemerkte Ordner-ID (existiert, nicht im Papierkorb)."""
        resp = self._request("GET", f"{DRIVE_FILES_ENDPOINT}/{folder_id}",
                             params={"fields": "id, trashed, mimeType"})
        if resp.status_code != 200:
            return False
        try:
            info = resp.json()
        except Exception:
            return False
        return (not info.get("trashed")
                and info.get("mimeType") == "application/vnd.google-apps.folder")

    def get_or_create_folder(self, folder_name: str = GDRIVE_DEFAULT_FOLDER_NAME, log_cb=None) -> str:
        """Findet oder erstellt den Zielordner und gibt dessen ID zurück.

        Angelegt wird nur, wenn die Suche erfolgreich war und nichts fand. Schlägt
        die Suche fehl, bricht der Aufruf ab: früher entstand dabei jedes Mal ein
        neuer Ordner gleichen Namens.
        """
        id_key = f"folder:{folder_name}"
        known = self._known_ids().get(id_key)
        if known:
            if self._folder_is_live(known):
                return known
            self._forget_id(id_key)

        safe_name = escape_query_value(folder_name)
        query = (f"name = '{safe_name}' and mimeType = 'application/vnd.google-apps.folder' "
                 f"and trashed = false")

        resp = self._request("GET", DRIVE_FILES_ENDPOINT,
                             params={"q": query, "fields": "files(id, name, createdTime)",
                                     "spaces": "drive", "orderBy": "createdTime"})
        if resp.status_code != 200:
            raise GDriveError(f"Drive-Ordnersuche fehlgeschlagen, es wird nichts neu "
                              f"angelegt ({self._short(resp)}).")
        files = resp.json().get("files", [])
        if files:
            folder_id = files[0]["id"]
            if log_cb:
                log_cb(f"Drive-Ordner '{folder_name}' gefunden.")
                if len(files) > 1:
                    log_cb(f"Hinweis: Den Ordner '{folder_name}' gibt es {len(files)}× in "
                           f"Drive; verwendet wird der älteste.")
            self._remember_id(id_key, folder_id)
            return folder_id

        resp = self._request("POST", DRIVE_FILES_ENDPOINT,
                             json={"name": folder_name, "mimeType": "application/vnd.google-apps.folder"})
        if resp.status_code in (200, 201):
            folder_id = resp.json().get("id")
            if log_cb:
                log_cb(f"✓ Drive-Ordner '{folder_name}' neu erstellt.")
            self._remember_id(id_key, folder_id)
            return folder_id

        raise GDriveError(f"Ordner konnte nicht erstellt werden: {self._short(resp)}")

    def _patch_content(self, file_id: str, payload: bytes, mime_type: str):
        """Überschreibt den Inhalt einer Datei über ihre ID.

        Gibt die Antwort zurück, None wenn die Datei nicht (mehr) existiert oder im
        Papierkorb liegt; andere Fehler werfen GDriveError.
        """
        resp = self._request("PATCH", f"{DRIVE_UPLOAD_ENDPOINT}/{file_id}",
                             params={"uploadType": "media",
                                     "fields": "id, name, trashed, webViewLink"},
                             headers={"Content-Type": mime_type}, data=payload,
                             timeout=UPLOAD_TIMEOUT)
        if resp.status_code in (404, 410):
            return None
        if resp.status_code != 200:
            raise GDriveError(f"Aktualisierung fehlgeschlagen ({self._short(resp)}).")
        try:
            info = resp.json()
        except Exception:
            info = {}
        if info.get("trashed"):
            return None
        return info

    def upload_or_update_file(self, file_name: str, content_str: str, mime_type: str = "text/markdown",
                              folder_name: str = GDRIVE_DEFAULT_FOLDER_NAME, folder_id: str = None,
                              log_cb=None) -> dict:
        """Legt eine Datei an oder überschreibt sie (Upsert).

        Der Upsert erhält die Drive-Datei-ID, sodass bereits in Gemini Notebook
        verknüpfte Quellen dieselbe Datei behalten. Reihenfolge: gemerkte ID direkt
        aktualisieren; sonst nach Namen suchen; nur wenn die Suche erfolgreich war
        und nichts fand, neu anlegen.
        """
        if not folder_id:
            folder_id = self.get_or_create_folder(folder_name, log_cb=log_cb)

        payload = content_str.encode("utf-8")
        id_key = f"{folder_id}/{file_name}"

        known = self._known_ids().get(id_key)
        if known:
            result = self._patch_content(known, payload, mime_type)
            if result is not None:
                if log_cb:
                    log_cb(f"✓ '{file_name}' in Drive aktualisiert.")
                return result
            self._forget_id(id_key)

        safe_name = escape_query_value(file_name)
        safe_folder = escape_query_value(folder_id)
        query = f"name = '{safe_name}' and '{safe_folder}' in parents and trashed = false"

        resp = self._request("GET", DRIVE_FILES_ENDPOINT,
                             params={"q": query, "fields": "files(id, name, createdTime)",
                                     "spaces": "drive", "orderBy": "createdTime"})
        if resp.status_code != 200:
            raise GDriveError(f"'{file_name}': Suche in Drive fehlgeschlagen, es wird "
                              f"keine zweite Datei angelegt ({self._short(resp)}).")
        existing = resp.json().get("files", [])

        if existing:
            target_id = existing[0]["id"]
            if len(existing) > 1 and log_cb:
                log_cb(f"Hinweis: '{file_name}' liegt {len(existing)}× im Drive-Ordner; "
                       f"aktualisiert wird die älteste Datei.")
            result = self._patch_content(target_id, payload, mime_type)
            if result is None:
                raise GDriveError(f"'{file_name}' konnte nicht aktualisiert werden "
                                  f"(Datei nicht mehr vorhanden).")
            self._remember_id(id_key, target_id)
            if log_cb:
                log_cb(f"✓ '{file_name}' in Drive aktualisiert.")
            return result

        metadata = {"name": file_name, "parents": [folder_id]}
        files_payload = {
            "data": ("metadata", json.dumps(metadata), "application/json; charset=UTF-8"),
            "file": (file_name, payload, mime_type),
        }
        resp = self._request("POST", f"{DRIVE_UPLOAD_ENDPOINT}?uploadType=multipart",
                             files=files_payload, timeout=UPLOAD_TIMEOUT)
        if resp.status_code in (200, 201):
            result = resp.json()
            self._remember_id(id_key, result.get("id"))
            if log_cb:
                log_cb(f"✓ '{file_name}' neu in Drive abgelegt.")
            return result

        raise GDriveError(f"'{file_name}' konnte nicht hochgeladen werden: {self._short(resp)}")

    def sync_files(self, files: list, folder_name: str, folder_id: str = None, log_cb=None) -> tuple:
        """Lädt mehrere Dateien hoch und meldet Erfolge und Fehler getrennt.

        Bewusst fehlertolerant: Der Export selbst ist zu diesem Zeitpunkt bereits
        fertig und lokal gespeichert. Ein fehlgeschlagener Upload darf daraus keinen
        Gesamtfehlschlag machen — er wird als Warnung zurückgegeben.
        """
        uploaded, errors = [], []
        if not files:
            return uploaded, errors
        if not folder_id:
            try:
                folder_id = self.get_or_create_folder(folder_name, log_cb=log_cb)
            except Exception as ex:
                return uploaded, [f"{file_name}: {ex}" for file_name, _, _ in files]
        for file_name, content, mime_type in files:
            try:
                self.upload_or_update_file(file_name, content, mime_type=mime_type,
                                           folder_name=folder_name, folder_id=folder_id,
                                           log_cb=log_cb)
                uploaded.append(file_name)
            except Exception as ex:
                errors.append(f"{file_name}: {ex}")
        return uploaded, errors
