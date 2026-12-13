"""Google-OAuth über Loopback-Redirect mit PKCE.

Ersetzt den bisherigen "Out-of-Band"-Flow (`urn:ietf:wg:oauth:2.0:oob`), bei dem die
Nutzerin einen Bestätigungscode aus dem Browser abtippen musste. Google hat OOB
abgekündigt und blockiert entsprechende Autorisierungsanfragen — der Drive-Sync war
damit auf neuen Installationen nicht mehr nutzbar.

Stattdessen startet die App einen kurzlebigen HTTP-Server auf 127.0.0.1, öffnet den
System-Browser und fängt die Weiterleitung selbst ab. Das funktioniert auf Android
und Desktop mit demselben Code und braucht keine zusätzliche Android-Berechtigung
(das Binden an Localhost ist berechtigungsfrei, INTERNET ist ohnehin gesetzt).

PKCE (RFC 7636) bindet den Autorisierungscode an diese eine Sitzung, sodass ein
abgefangener Code für sich genommen wertlos ist.
"""
import base64
import hashlib
import os
import secrets
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer

import requests

AUTH_ENDPOINT = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"

# Wie lange auf die Rückleitung aus dem Browser gewartet wird.
AUTH_TIMEOUT_SECONDS = 300

# Der Token-Tausch findet in dem Moment statt, in dem der Browser noch im
# Vordergrund und die App im Hintergrund ist. Android schränkt den Netzzugriff von
# Hintergrundprozessen je nach Zustand ein — die Namensauflösung schlägt dann fehl
# ("Failed to resolve 'oauth2.googleapis.com'"), obwohl im Browser alles lief.
# Sobald die Nutzerin zur App zurückkehrt, funktioniert das Netz wieder. Deshalb
# wird über einen Zeitraum wiederholt, der das Zurückwechseln abdeckt.
TOKEN_RETRY_ATTEMPTS = 10
TOKEN_RETRY_DELAY_SECONDS = 3

_SUCCESS_HTML = """<!doctype html><html lang="de"><head><meta charset="utf-8">
<title>Verbunden</title></head>
<body style="font-family:system-ui;text-align:center;padding:3rem;background:#121318;color:#E4E6EC">
<h2>&#10003; Google Drive verbunden</h2>
<p>Du kannst dieses Fenster schlie&szlig;en und zur App zur&uuml;ckkehren.</p>
</body></html>"""

_ERROR_HTML = """<!doctype html><html lang="de"><head><meta charset="utf-8">
<title>Fehlgeschlagen</title></head>
<body style="font-family:system-ui;text-align:center;padding:3rem;background:#121318;color:#E4E6EC">
<h2>Verbindung fehlgeschlagen</h2>
<p>Bitte kehre zur App zur&uuml;ck und versuche es erneut.</p>
</body></html>"""


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _post_token(data: dict, log_cb=None) -> dict:
    """Ruft den Google-Token-Endpunkt auf und wiederholt bei Netzproblemen.

    Ein einzelner Fehlversuch ist hier kein Grund aufzugeben: Die Anfrage fällt
    zeitlich mit dem Wechsel zwischen Browser und App zusammen, und genau dann ist
    die Namensauflösung auf Android zeitweise nicht verfügbar.
    """
    last_error = None

    for attempt in range(1, TOKEN_RETRY_ATTEMPTS + 1):
        try:
            resp = requests.post(TOKEN_ENDPOINT, data=data, timeout=20)
        except requests.exceptions.RequestException as ex:
            last_error = ex
            if log_cb:
                log_cb(f"Netzwerk noch nicht bereit (Versuch {attempt}/{TOKEN_RETRY_ATTEMPTS})...")
            time.sleep(TOKEN_RETRY_DELAY_SECONDS)
            continue

        if resp.status_code == 200:
            return resp.json()

        # Inhaltliche Ablehnung durch Google — Wiederholen hilft nicht.
        if data.get("grant_type") == "refresh_token" and _error_code(resp) == "invalid_grant":
            raise RefreshTokenExpiredError(
                "Die Google-Anmeldung ist abgelaufen oder wurde widerrufen. Bitte in den "
                "Einstellungen Google Drive neu verbinden. (Steht die App in der Google "
                "Cloud Console noch auf „Testing“, läuft die Anmeldung nach 7 Tagen ab.)")
        raise RuntimeError(_describe_token_error(resp))

    raise RuntimeError(
        "Google konnte nicht erreicht werden. Das passiert, wenn Android den "
        "Netzzugriff kurzzeitig einschränkt, während die App im Hintergrund ist.\n"
        "Bitte die App im Vordergrund lassen und die Anmeldung erneut starten.\n"
        f"Technisch: {last_error}"
    )


class RefreshTokenExpiredError(RuntimeError):
    """Google lehnt das Refresh-Token ab (abgelaufen oder widerrufen)."""


def _error_code(resp) -> str:
    try:
        return str(resp.json().get("error", ""))
    except Exception:
        return ""


def _describe_token_error(resp) -> str:
    """Übersetzt eine Google-Fehlerantwort in etwas Handhabbares."""
    try:
        payload = resp.json()
        code = payload.get("error", "")
        detail = payload.get("error_description", "")
    except Exception:
        return f"Token-Abruf fehlgeschlagen ({resp.status_code}): {resp.text[:200]}"

    hints = {
        "invalid_client": "Client-ID oder Client-Secret stimmen nicht. Bitte die "
                          "client_secrets.json erneut auswählen.",
        "invalid_grant": "Der Anmeldecode ist abgelaufen oder wurde schon verwendet. "
                         "Bitte die Anmeldung neu starten.",
        "redirect_uri_mismatch": "Die OAuth-Client-ID erlaubt keine Loopback-Weiterleitung. "
                                 "Sie muss vom Typ 'Desktop-App' sein.",
    }
    hint = hints.get(code)
    return f"{hint}\n(Google: {code} — {detail})" if hint else \
        f"Google hat den Token-Abruf abgelehnt: {code} — {detail}"


class _CallbackHandler(BaseHTTPRequestHandler):
    """Nimmt die Weiterleitung von Google entgegen und legt den Code im Server ab."""

    def do_GET(self):  # noqa: N802 (von BaseHTTPRequestHandler vorgegeben)
        query = urllib.parse.urlparse(self.path).query
        params = urllib.parse.parse_qs(query)

        self.server.auth_code = (params.get("code") or [None])[0]
        self.server.auth_error = (params.get("error") or [None])[0]
        self.server.auth_state = (params.get("state") or [None])[0]

        body = (_SUCCESS_HTML if self.server.auth_code else _ERROR_HTML).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

        self.server.received.set()

    def log_message(self, *args):
        """Unterdrückt die Standard-Konsolenausgabe des Servers."""


class LoopbackAuthFlow:
    """Ein einmalig verwendbarer Autorisierungsvorgang."""

    def __init__(self, client_id: str, client_secret: str = None, scopes=None):
        if not client_id:
            raise ValueError("Es sind keine Google-Zugangsdaten hinterlegt.")

        self.client_id = client_id
        self.client_secret = client_secret
        self.scopes = scopes or ["https://www.googleapis.com/auth/drive.file"]

        self._verifier = _b64url(os.urandom(64))
        self._challenge = _b64url(hashlib.sha256(self._verifier.encode("ascii")).digest())
        self._state = secrets.token_urlsafe(24)

        self._server = None
        self._thread = None
        self.redirect_uri = None

    # --- Ablauf ---

    def start(self) -> str:
        """Startet den lokalen Server und liefert die Google-Anmelde-URL."""
        self._server = HTTPServer(("127.0.0.1", 0), _CallbackHandler)
        self._server.received = threading.Event()
        self._server.auth_code = None
        self._server.auth_error = None
        self._server.auth_state = None

        port = self._server.server_address[1]
        self.redirect_uri = f"http://127.0.0.1:{port}"

        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

        params = {
            "client_id": self.client_id,
            "redirect_uri": self.redirect_uri,
            "response_type": "code",
            "scope": " ".join(self.scopes),
            "access_type": "offline",
            "prompt": "consent",
            "code_challenge": self._challenge,
            "code_challenge_method": "S256",
            "state": self._state,
        }
        return f"{AUTH_ENDPOINT}?{urllib.parse.urlencode(params)}"

    def wait_for_code(self, timeout: int = AUTH_TIMEOUT_SECONDS) -> str:
        """Blockiert, bis Google zurückleitet. Wirft bei Abbruch oder Zeitablauf."""
        if self._server is None:
            raise RuntimeError("start() muss vor wait_for_code() aufgerufen werden.")

        if not self._server.received.wait(timeout):
            raise TimeoutError("Zeitüberschreitung – die Google-Anmeldung wurde nicht abgeschlossen.")

        if self._server.auth_error:
            raise RuntimeError(f"Google hat die Anmeldung abgelehnt: {self._server.auth_error}")

        # Schützt gegen untergeschobene Weiterleitungen fremder Ursprünge.
        if self._server.auth_state != self._state:
            raise RuntimeError("Sicherheitsprüfung fehlgeschlagen (state stimmt nicht überein).")

        if not self._server.auth_code:
            raise RuntimeError("Google hat keinen Autorisierungscode zurückgegeben.")

        return self._server.auth_code

    def exchange(self, code: str, log_cb=None) -> dict:
        """Tauscht den Autorisierungscode gegen Access- und Refresh-Token."""
        data = {
            "code": code,
            "client_id": self.client_id,
            "grant_type": "authorization_code",
            "redirect_uri": self.redirect_uri,
            "code_verifier": self._verifier,
        }
        if self.client_secret:
            data["client_secret"] = self.client_secret

        return _post_token(data, log_cb=log_cb)

    def close(self) -> None:
        """Fährt den lokalen Server herunter. Mehrfachaufruf ist unschädlich."""
        if self._server is not None:
            try:
                self._server.shutdown()
                self._server.server_close()
            except Exception:
                pass
            self._server = None


def refresh_access_token(client_id: str, client_secret: str, refresh_token: str) -> dict:
    """Erneuert ein abgelaufenes Access-Token."""
    data = {
        "client_id": client_id,
        "refresh_token": refresh_token,
        "grant_type": "refresh_token",
    }
    if client_secret:
        data["client_secret"] = client_secret

    return _post_token(data)
