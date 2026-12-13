"""App-weiter Sperr- und Abbruch-Mechanismus für lange Abrufe.

Zwei Probleme werden hier gelöst:

1. Bislang sperrte jede View nur ihre eigenen Buttons. Historien-Sync und
   Schnellabruf konnten dadurch gleichzeitig laufen und schrieben konkurrierend
   in dieselbe Cache-Datei.
2. Die mobilen Abrufe kannten keinen Abbruch. Ein Jahres-Export bindet das Gerät
   über viele Minuten, ohne dass die Nutzerin ihn stoppen kann.

Die Desktop-Version macht beides bereits richtig (`is_running`, `cancel_requested`);
dieses Modul überträgt das Verhalten auf die mobile Version.
"""
import os
import sys
import threading

try:
    from app_log import debug_log
except ImportError:  # Entwicklungsmodus am PC: Modul liegt im Projekt-Root
    _PARENT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
    if _PARENT not in sys.path:
        sys.path.insert(0, _PARENT)
    from app_log import debug_log


class TaskRunner:
    """Erlaubt genau einen laufenden Hintergrund-Task und bietet kooperativen Abbruch."""

    def __init__(self):
        self._lock = threading.Lock()
        self._cancel = threading.Event()
        self._owner = None
        self._listeners = []

    # --- Lebenszyklus ---

    def try_begin(self, owner: str) -> bool:
        """Beansprucht den Runner. False, wenn bereits ein Task läuft."""
        with self._lock:
            if self._owner is not None:
                return False
            self._owner = owner
            self._cancel.clear()
        self._notify()
        return True

    def end(self) -> None:
        with self._lock:
            self._owner = None
            self._cancel.clear()
        self._notify()

    # --- Abbruch ---

    def request_cancel(self) -> None:
        self._cancel.set()
        self._notify()

    @property
    def cancel_requested(self) -> bool:
        return self._cancel.is_set()

    # --- Status ---

    @property
    def is_running(self) -> bool:
        return self._owner is not None

    @property
    def owner(self):
        return self._owner

    # --- Benachrichtigung der Views ---

    def add_listener(self, callback) -> None:
        """Registriert einen Callback, der bei jedem Statuswechsel aufgerufen wird.

        So können alle Views ihre Buttons synchron sperren und entsperren, auch die
        gerade nicht sichtbaren.
        """
        self._listeners.append(callback)

    def _notify(self) -> None:
        for callback in list(self._listeners):
            try:
                callback(self)
            except Exception as ex:
                # Ein defekter Listener darf den laufenden Export nicht abbrechen.
                debug_log(f"[TaskRunner] Listener-Fehler: {ex}")
