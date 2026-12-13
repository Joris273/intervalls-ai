# Intervalls AI – Intervals.icu-Exporter für Gemini Notebook

Holt Trainings- und Gesundheitsdaten aus deinem [Intervals.icu](https://intervals.icu)-Konto,
wertet sie aus und legt sie als Markdown-Dossiers in deinem Google Drive ab. Dort nutzt du
sie als Quellen in Gemini Notebook (früher NotebookLM) und kannst deine KI fragen:
„Wie war mein Training heute im Vergleich zu vor vier Wochen?“

Kostenlos, ohne Werbung, ohne Server: Die Daten gehen nur zwischen deinem Handy,
Intervals.icu und deinem eigenen Google Drive hin und her.

---

## Für Freunde: App installieren und einrichten

**Du brauchst:** ein Android-Handy (Android 7 oder neuer, 64 Bit), ein Konto bei
Intervals.icu mit deinen Trainingsdaten und ein Google-Konto.

### 1. App herunterladen und installieren
1. Öffne auf dem Handy die Seite [Releases](../../releases/latest) und lade
   **`IntervalsAI-<Version>.apk`** herunter.
2. Tippe die Datei an. Android fragt, ob dein Browser Apps installieren darf: erlauben.
3. Google Play Protect warnt eventuell vor einer „unbekannten App“, weil sie nicht aus
   dem Play Store kommt. Wähle **„Trotzdem installieren“**.

Updates installierst du genauso: neue APK laden und drüber installieren. Deine
Einstellungen und Daten bleiben dabei erhalten.

### 2. Intervals.icu verbinden
1. Melde dich am Rechner oder im Handy-Browser bei Intervals.icu an.
2. Öffne **Settings** und scrolle ganz nach unten zu **Developer Settings**.
3. Erzeuge dort einen **API Key** und kopiere ihn.
4. Trage ihn in der App unter **Einstellungen → API Key** ein und tippe auf
   **„Einstellungen speichern“**.

Der Schlüssel wird nur verschlüsselt auf deinem Handy gespeichert.

### 3. Google Drive verbinden
1. In der App unter **Einstellungen → Google Drive & NotebookLM** auf **„Google-Konto“**
   tippen.
2. Im Browser mit deinem Google-Konto anmelden und den Zugriff erlauben. Die App
   bekommt nur Zugriff auf die Dateien, die sie selbst anlegt, nicht auf den Rest
   deines Drive.
3. Zurück in der App steht „Verbunden“. Die App legt in deinem Drive den Ordner
   `NotebookLM_Intervals` an.

Den Knopf „OAuth-Daten“ brauchst du nicht. Er ist nur für Leute mit eigenem
Google-Cloud-Projekt.

### 4. Nach dem Training: ein Klick
Tippe im Tab **Quick-Export** auf **„Nach dem Training“**. Die App holt die Einheiten der
letzten 7 Tage mit voller Detailtiefe, aktualisiert Historie und Detailarchiv und lädt
alles nach Drive. Beim allerersten Mal holt sie einmalig dein ganzes letztes Jahr nach.
Das dauert ein paar Minuten.

### 5. In Gemini Notebook nutzen
1. Öffne [Gemini Notebook](https://notebooklm.google.com) und lege ein Notebook an.
2. Füge aus Google Drive die Dateien aus `NotebookLM_Intervals` als Quellen hinzu (siehe
   „Die Exporte“ unten).
3. Stell deine Fragen, zum Beispiel: „Vergleiche meine letzte Intervalleinheit mit einer
   ähnlichen vor vier Wochen“ oder „Wie hat sich meine aerobe Effizienz entwickelt?“

Wenn du eine Datei neu exportierst, aktualisiere die Quelle in Gemini Notebook, falls
sie dort noch den alten Stand zeigt.

### Datenschutz
Siehe [Datenschutzerklärung](https://joris273.github.io/intervalsai/datenschutz.html) und
[Nutzungsbedingungen](https://joris273.github.io/intervalsai/nutzungsbedingungen.html).
Die Auswertungen sind keine medizinische Beratung.

---

## Die Exporte

| Datei | Inhalt |
|---|---|
| `gemini_quick_export.md` | Einheiten der letzten 7 Tage in voller Tiefe: Kennzahlen, Zonen, Intervalle, Pacing-Phasen, Belastungsspitzen, Bestwerte, Verlaufsprofil, Erholungszustand und Einordnung gegen die letzten 90 Tage |
| `gemini_training_history.md` | Jahresüberblick: Bestwerte je Monat, aerobe Effizienz, Belastungsbilanz mit Rampenrate, Intensitätsverteilung mit Polarisationsindex, Schlüsseleinheiten, Erholung und HRV-Phasen |
| `gemini_training_details.md` | Detailarchiv: jede Einheit der letzten 12 Wochen (einstellbar 8/12/16) in voller Tiefe, für Vergleiche „heute gegen vor ein paar Wochen“ |
| `gemini_training_plan.md` | geplante Workouts aus dem Intervals.icu-Kalender, mit Zielen relativ und absolut |
| `gemini_spezial_export.md` | auf Wunsch: frei gewählter Zeitraum in voller Tiefe (Tab „Historie“), wird je Lauf überschrieben |

Kernkennzahlen wie NP, IF, TSS, EF, Entkopplung und CTL/ATL übernimmt die App von
Intervals.icu. Selbst berechnet werden Pacing-Phasen, Belastungsspitzen und ihre
Einordnung in deine Zonen (inklusive Sweetspot-Band), der Polarisationsindex je Monat
nach Treff et al. (2019) aus den summierten Leistungszonen und HRV-Phasen als
7-Tage-Mittel von ln rMSSD gegen die eigene Baseline (Plews et al. 2012). Jede Datei
beginnt mit einer Lesehilfe, die diese Regeln und ihre Grenzen nennt.

---

## Für Entwickler

Zwei Anwendungen teilen sich dieselbe Analyse-Logik:

| | Desktop | Android |
|---|---|---|
| Einstieg | `intervalls_history_ai.py` | `android_app/main.py` |
| Oberfläche | CustomTkinter | Flet 0.86.5 (Flutter) |
| Paketierung | PyInstaller | `flet build apk` über `android_app/build_and_sign.py` |

Freigegeben wird nur die Android-App. Die Desktop-Fassung bleibt im Repository, bekommt
aber keine neuen Funktionen.

### Projektstruktur

```
intervals_analysis.py       Reine Auswerte- und Markdown-Logik, GUI- und netzfrei
intervals_api.py            Intervals.icu-API: Session, Retry, Profil, Aktivitäten, Streams
export_support.py           Export-Schritte mit Netzzugriff, 1-Klick-Ablauf (run_one_click)
training_plan.py            Geplante Workouts → Markdown
app_paths.py, secure_store.py, app_log.py   Pfade, Verschlüsselung, Diagnose
intervalls_history_ai.py    Desktop-Anwendung
android_app/                Android-App (siehe android_app/README.md)
oauth_seiten/               Quelle der Startseite und Datenschutzerklärung (GitHub Pages)
docs/architecture.md        Architektur und technische Entscheidungen
tools/api_scanner.py        Werkzeug zum Erkunden der Intervals.icu-API
```

Die gemeinsamen Module im Projekt-Root kopiert `android_app/prepare_bundle.py` beim Build
ins App-Bundle. Welche das sind, wird automatisch aus den Importen ermittelt.

### Tests

```powershell
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = "1"
python -m pytest test_intervals_analysis.py test_training_plan.py test_parity.py android_app/test_mobile_app.py android_app/test_audit_robustness.py -q
```

### Android-Build

Nur mit Flet 0.86.5 bauen (eigene virtuelle Umgebung), Details in
[docs/architecture.md](docs/architecture.md). `build_and_sign.py` baut, prüft den Inhalt
und signiert mit dem Release-Schlüssel. Der Schlüssel, sein Passwort und die
OAuth-Client-Datei liegen bewusst nicht im Repository.

### Sicherheit

* **Keine Zugangsdaten im Repository.** Der Google-OAuth-Client (Typ „Desktop-App“)
  wird erst beim Build aus `~/.intervalsai/oauth_client.json` als Modul `oauth_builtin`
  in die APK geschrieben. Google stuft Client-ID und -Secret installierter Apps nicht als
  geheim ein; geschützt wird über PKCE und die eigene Anmeldung jeder Person. Eigene
  Zugangsdaten in den App-Einstellungen haben Vorrang.
* **Drive-Zugriff nur über `drive.file`:** Die App sieht ausschliesslich ihre eigenen
  Dateien.
* Intervals.icu-API-Key und Google-Token liegen verschlüsselt im privaten App-Speicher.
* **Berechtigungen:** `INTERNET`, dazu `ACCESS_NETWORK_STATE` (von Flutter ergänzt).
  Kein Zugriff auf Standort, Speicher, Kamera oder Kontakte.

## Lizenz

[MIT](LICENSE)
