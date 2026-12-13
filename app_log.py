"""Sparsame Diagnose-Ausgabe für Desktop- und Android-Version.

Warum es das gibt: Verstreute `print()`-Aufrufe landen auf Android im Logcat und
sind dort für Endnutzer weder sichtbar noch nützlich — sichtbare Fehlermeldungen
laufen ohnehin über die Oberfläche. Im Normalbetrieb schweigt die App deshalb.

Zum Nachvollziehen eines Problems lässt sich die Ausgabe über die
Umgebungsvariable `INTERVALSAI_DEBUG` einschalten:

    Windows:  $env:INTERVALSAI_DEBUG = "1"
    Android:  adb shell setprop debug.intervalsai 1   (nicht unterstützt — hier
              hilft nur ein Debug-Build mit gesetzter Variable)

Bewusst minimal gehalten: kein Logging-Framework, keine Handler, keine
Konfigurationsdatei. Die App braucht nichts davon.
"""
import os

# Werte, die als "eingeschaltet" gelten. Alles andere — auch "0", "false" oder
# eine leere Variable — bedeutet: still.
_TRUTHY = {"1", "true", "yes", "on", "ja"}

ENV_VAR = "INTERVALSAI_DEBUG"


def debug_enabled() -> bool:
    """Ist die Diagnose-Ausgabe eingeschaltet?

    Wird bei jedem Aufruf neu gelesen, damit sich der Schalter auch zur Laufzeit
    umlegen lässt (etwa aus einem Test heraus).
    """
    return str(os.environ.get(ENV_VAR, "")).strip().lower() in _TRUTHY


def debug_log(message) -> None:
    """Gibt `message` aus — aber nur, wenn die Diagnose eingeschaltet ist.

    Eine kaputte Ausgabe darf nie den Ablauf stören: Schlägt das Schreiben fehl
    (auf Android ist stdout je nach Start nicht angebunden), wird das stumm
    hingenommen.
    """
    if not debug_enabled():
        return
    try:
        print(message)
    except Exception:
        pass
