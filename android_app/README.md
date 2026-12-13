# Intervals.icu AI-Exporter — Android-App (Flet + Flutter)

Mobile Portierung des Intervals.icu AI-Exporters. Nutzt **Flet** (Python auf Flutter-Basis)
und bindet die Analyse-Logik aus `intervals_analysis.py` ein, die als **einzige Quelle** im
Projekt-Root liegt und beim Build ins Bundle gestaged wird.

---

## ✨ Funktionen

1. **⚡ Nach dem Training (1 Tipp)** — sucht neue Einheiten seit dem letzten Export,
   wertet sie mit **voller Tiefenanalyse** aus und legt das Dossier ab. Keine Auswahl,
   keine Entscheidungen. Gibt es nichts Neues, sagt die App das und tut nichts.
2. **⚡ Quick-Export** — letzte 5/10/15 Einheiten auslesen, gezielt auswählen, Outdoor-
   Fahrten und -Läufe automatisch mit Tiefenanalyse versehen, als Markdown für
   NotebookLM aufbereiten.
3. **📅 Trainingsplan** — geplante Workouts aus dem Intervals.icu-Kalender (etwa aus
   TrainerDay) als `gemini_training_plan.md`, jeder Schritt mit Ziel in % und absolut.
   Eigener Button; läuft zusätzlich bei „Nach dem Training" und beim Quick-Export mit.
   Zeitraum in den Einstellungen: 7/14/21/28 Tage (Standard 14).
4. **⚙ HRV-Kontext** — Touch-optimierte Erfassung nicht-trainingsbedingter Einflüsse
   (Alkohol, Infekt, Stress, freie Notiz).
5. **📚 Historie** — Jahres-Synchronisierung mit inkrementellem Cache.
   Lange Läufe lassen sich **jederzeit abbrechen**; der erreichte Stand bleibt erhalten.
6. **☁ Google-Drive-Sync** — Upsert in einen Zielordner, sodass in NotebookLM verknüpfte
   Quellen automatisch aktuell bleiben.
7. **💾 Speichern & Teilen** — den zuletzt erzeugten Markdown-Export über den
   System-Dialog (SAF) als Datei speichern oder mit anderen Apps teilen.
8. **📄 Optionale JSON-Datei** — Erzeugt werden standardmässig nur die beiden
   Markdown-Dateien. Das maschinenlesbare JSON lässt sich in den Einstellungen über den
   Schalter „Zusätzliche JSON-Datei" zuschalten.

---

## 🚀 Vorschau am PC

```powershell
cd c:\Python\intervalls_abruf\android_app
python main.py
```

---

## 📱 Release-APK bauen

Der Build läuft in zwei Schritten. `prepare_bundle.py` stellt zunächst den Python-Payload
zusammen — die gemeinsamen Module aus dem Projekt-Root kommen hinzu, Tests, `__pycache__`
und Zugangsdaten bleiben draußen.

```powershell
cd c:\Python\intervalls_abruf\android_app

# Einmalig: Passwort für den Release-Keystore festlegen
$env:INTERVALS_KEYSTORE_PASS = "<dein-sicheres-passwort>"

python build_and_sign.py            # bauen + signieren
python build_and_sign.py --install  # zusätzlich per adb installieren
```

Beim ersten Lauf wird ein **Release-Keystore** unter `~/.intervalsai/release.keystore`
erzeugt.

> ⚠️ **Sichere Keystore und Passwort.** Ohne sie kannst du für bereits installierte Apps
> keine Updates mehr ausliefern — Android verweigert Updates mit abweichender Signatur.
> Ein Rückfall auf den Android-Debug-Keystore ist bewusst nicht möglich: dessen Schlüssel
> ist öffentlich bekannt.

Anpassbare Umgebungsvariablen: `INTERVALS_KEYSTORE`, `INTERVALS_KEYSTORE_PASS`,
`INTERVALS_KEY_ALIAS`, `ANDROID_HOME`, `JAVA_HOME`, `ADB_PATH`.

Das fertige Artefakt landet unter `release/IntervalsAI.apk` im Projekt-Root.

**Build-Verzeichnis außerhalb des Projekts.** Staging und Flutter/Gradle-Build laufen unter
`%LOCALAPPDATA%\IntervalsAI\build` (überschreibbar mit `INTERVALSAI_BUILD_DIR`). Der Build
erzeugt dort rund 18 500 Dateien mit Pfaden bis 261 Zeichen. Im Projekt liegend blockierte
das die Google-Drive-Synchronisierung des Projektordners. Ohne `LOCALAPPDATA` (CI unter Linux)
bleibt es bei `android_app/build`.

**Nur eine Prozessor-Architektur (`arm64-v8a`).** Ohne diese Einschränkung packt Flet
drei native Laufzeiten in eine Datei — gemessen 146 MB der 157 MB, während der eigene
Code 0,16 MB ausmacht. `armeabi-v7a` brauchen nur echte 32-Bit-Geräte, `x86_64`
ausschliesslich Emulatoren. Für ein solches Gerät lässt sich der Build umstellen:

```powershell
$env:INTERVALSAI_ARCH = "arm64-v8a,armeabi-v7a"
```

**Zwei Eigenheiten des Builds, die sonst irritieren:**

* *Warum heisst das Staging manchmal `stage2`?* Windows hält nach einem Build Handles auf
  einzelne Gradle-Dateien, sodass sich das Verzeichnis nicht leeren lässt. Dann weicht der
  Build auf `stage2`, `stage3` … aus. Das ist Absicht: Ein Build im Altbestand führt dazu,
  dass Flet den Python-Payload unvollständig packt — im Bundle läge dann nur `ui/` und die
  App startete nicht.
* *Warum prüft der Build vor dem Signieren?* Genau deshalb. Ein unvollständiges Bundle
  soll gar nicht erst signiert und ausgeliefert werden.

Die Staging-Verzeichnisse dürfen jederzeit gelöscht werden; sie werden neu erzeugt.

---

## 🔐 Google Drive einrichten

**Normalfall (seit 1.5.1):** Die veröffentlichte APK bringt einen OAuth-Client mit. In der
App genügt *Einstellungen → Google-Konto* und die Anmeldung im Browser. Der Client wird
beim Build aus `~/.intervalsai/oauth_client.json` erzeugt und steht nie im Repository.
Google stuft Client-ID und -Secret installierter Apps nicht als geheim ein; geschützt
wird über PKCE und die eigene Anmeldung, und `drive.file` erlaubt nur die eigenen Dateien.

**Optional: eigenes Google-Cloud-Projekt.** Eigene Zugangsdaten haben Vorrang vor dem
eingebauten Client (ein Wechsel erfordert eine neue Anmeldung):

1. In der [Google Cloud Console](https://console.cloud.google.com/) ein Projekt anlegen und
   die **Google Drive API** aktivieren.
2. Unter *Anmeldedaten* eine **OAuth-Client-ID vom Typ „Desktop-App"** erstellen.
3. Die JSON-Datei herunterladen — auf dem Smartphone landet sie im Download-Ordner.
4. In der App: *Einstellungen → Eigene Google-Zugangsdaten hinterlegen* →
   **„📁 client_secrets.json auswählen"**. Der System-Dialog öffnet sich, du wählst die
   Datei aus; die App liest sie direkt ein. Abtippen oder kopieren ist nicht nötig.
   *(Liegt die Datei nicht auf dem Gerät, lassen sich Client-ID und Secret darunter auch
   einzeln eintragen — so, wie die Cloud Console sie anzeigt.)*
5. *Google-Konto verwalten* → im Browser anmelden und bestätigen.

Die Anmeldung nutzt **Loopback-Redirect mit PKCE**. Die App fängt die Weiterleitung über
einen kurzlebigen lokalen Server ab — kein Abtippen von Codes. Der frühere
Out-of-Band-Weg (`urn:ietf:wg:oauth:2.0:oob`) wurde von Google abgeschaltet.

> **Während der Anmeldung die App nicht wegwischen.** Der Tausch des Codes gegen das
> Token fällt genau in den Moment, in dem der Browser noch im Vordergrund ist. Android
> schränkt den Netzzugriff von Hintergrundprozessen dann zeitweise ein, sodass die
> Namensauflösung fehlschlägt. Die App wiederholt den Versuch etwa 30 Sekunden lang und
> zeigt den Fortschritt an — kehre in dieser Zeit einfach zur App zurück.

---

## 📂 Wo liegen die Daten?

Einstellungen, Historien-Cache und Exporte liegen im **persistenten Datenverzeichnis** der
Plattform (`FLET_APP_STORAGE_DATA`, auf dem Desktop `%APPDATA%\IntervalsAI`). Das
App-Bundle-Verzeichnis wird bei App-Updates neu entpackt und ist deshalb ungeeignet.

Da dieses Verzeichnis auf Android app-privat ist, führt der Weg zu den Exporten über den
**Teilen-/Speichern-Button** oder über den Google-Drive-Sync.

Der API-Key wird mit einem **pro Installation zufällig erzeugten** Schlüssel verschlüsselt.

---

## 🔎 Diagnose-Ausgaben

Im Normalbetrieb schweigt die App. Für die Fehlersuche lässt sich die Protokollausgabe
über die Umgebungsvariable `INTERVALSAI_DEBUG=1` einschalten (`app_log.debug_log`).
Sichtbare Fehlermeldungen laufen unabhängig davon immer über die Oberfläche.

---

## 🧪 Tests

```powershell
cd c:\Python\intervalls_abruf
python -m pytest test_intervals_analysis.py test_training_plan.py test_parity.py android_app/test_mobile_app.py -q
```
