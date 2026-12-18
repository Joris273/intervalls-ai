# Architektur IntervalsAI

Zwei Anwendungen auf gemeinsamer Logik: Desktop (`intervalls_history_ai.py`,
CustomTkinter, PyInstaller) und Android (`android_app/`, Flet 0.86.5). Beide
erzeugen Markdown-Dossiers für Gemini Notebook (früher NotebookLM).

## Gemeinsame Module (Projektwurzel)

| Modul | Aufgabe |
|---|---|
| `intervals_analysis.py` | reine Auswerte- und Markdown-Logik, GUI- und netzfrei |
| `intervals_api.py` | `IntervalsApiService`: Session, Retry, Profil, Aktivitäten, Wellness, Streams, Kurven, `process_single_activity` |
| `export_support.py` | Export-Schritte mit Netzzugriff: Auswahl (Woche, neu, Nachlauf), Cache-Upsert, Kurven-Nachlauf, Trainingsplan |
| `training_plan.py` | Plan-Dossier aus `/athlete/{id}/events?resolve=true` |
| `app_paths.py`, `secure_store.py`, `app_log.py` | Pfade, Verschlüsselung, Debug-Log |

`android_app/prepare_bundle.py` staged die gemeinsamen Module beim Build (per AST
ermittelt). Keine Zweitkopie in `android_app/`.

## Android

- `main.py`: Navigation (Quick-Export / Historie / Einstellungen), `TaskRunner` (ein Lauf zur Zeit).
- `ui/quick_view.py`: Tab „Quick-Export“: Liste, „Auswahl exportieren“, **1-Klick „Nach dem Training“**, Plan.
- `ui/history_view.py`: Tab „Historie“: Jahresabruf, Spezialexport nach Zeitraum.
- `ui/settings_view.py`: Zugangsdaten, Drive, Optionen.
- `ui/export_helpers.py`: lokale Dateien schreiben, Drive-Sync.
- `services/storage_service.py`: verschlüsselte Konfiguration + Historien-Cache (JSON) im
  update-sicheren Verzeichnis `FLET_APP_STORAGE_DATA`; `.bak`-Sicherungen.
- `services/gdrive_sync.py`, `services/oauth_pkce.py`: Drive-Upload (Scope `drive.file`),
  Loopback + PKCE. OAuth-Client: eigene hinterlegte Daten zuerst, sonst der beim Build
  eingebaute (`oauth_builtin`, erzeugt von `prepare_bundle.write_builtin_oauth` aus
  `~/.intervalsai/oauth_client.json`, nie im Repository). Clientwechsel verwirft das Token.

## Veröffentlichung

- Öffentlicher Zweig `main` auf GitHub (Joris273), Autor = GitHub-noreply-Adresse.
  `docs/state.md` ist lokal und nicht öffentlich. Freunde laden die signierte APK unter
  „Releases“. CI baut nur auf Knopfdruck (debug-signiert, nicht zum Verteilen).

## Exportdateien (feste Namen, `android_app/config.py`)

| Datei | Inhalt | erzeugt von |
|---|---|---|
| `gemini_quick_export.md` | volle Tiefe, Einheiten der letzten 7 Tage (1-Klick) bzw. Auswahl | 1-Klick, Auswahl |
| `gemini_training_history.md` | Jahresüberblick, Monatswerte, letzte 60 Tage als Zeilen | 1-Klick, Historie |
| `gemini_training_details.md` | Detailarchiv: volle Tiefe der letzten N Wochen (8/12/16) aus dem Cache | 1-Klick, Historie |
| `gemini_spezial_export.md` | volle Tiefe für frei gewählten Zeitraum | Spezialexport |
| `gemini_training_plan.md` | geplante Workouts | jeder Lauf |

Upload per Name-Upsert; die Datei-ID je Name wird lokal gemerkt
(`gdrive_file_ids`), damit Gemini-Notebook-Quellen ihre ID behalten.

## Cache (`intervals_history_cache.json`)

`{"activities": [...]}`, je Einheit das Ergebnis von `extract_metrics`, gekürzt
durch `export_support.strip_timeseries` (Sekunden-Zeitreihe raus, verdichtetes
Verlaufsprofil `series_profile` bleibt). Zusatzfelder ohne Bruch:
`power_curve_unavailable` (Einheit hat keine Kurve), `deep_missing` (Tiefenanalyse
fehlgeschlagen, wird nachgeholt). Alte Einträge ohne diese Felder bleiben gültig.

## Wichtige Entscheidungen

- Kernkennzahlen (NP, IF, TSS, EF, Entkopplung, CTL/ATL) kommen von Intervals.icu,
  an Echtdaten geprüft (13.12.2026). Eigene Rechnungen: Phasen, Efforts,
  Histogramme, Monats-Polarisationsindex (Treff 2019 aus summierten Leistungszonen),
  HRV-Trend (7-Tage-Mittel ln rMSSD).
- Effort-Klassen aus den Leistungszonen der Einheit samt Sweetspot-Band (SS).
- Retry: nur Netz, 5xx, 429; jedes 4xx endgültig.
- Detailtiefe des Quick-Exports ist harte Anforderung (Bericht vor Kürzen, `do_deep=True`).
- 1-Klick-Ablauf zentral in `export_support.run_one_click` (365-Tage-Liste, Wellness
  365+42 Tage, 7-Tage-Fenster frisch, Nachlauf fehlender/flacher Einheiten, Kurven-Nachlauf,
  danach Quick/Historie/Details). `process_full_depth` wird auch von „Historie“ genutzt.
- Cache-Migration v2 (`export_support.migrate_cache`) einmalig, vorher Kopie `.pre-v2`.
- Desktop-Zwilling bekommt keine neuen Funktionen (E6); Parität über `test_parity.py`.
- Befinden (intervals.icu-Wellness `fatigue, soreness, stress, mood, motivation, injury`,
  Skala 1–4, 1 = bestens; `sleepQuality` gehört nicht dazu): `BEFINDEN_FIELDS`, `befinden_text`
  („2 – normal“, sonst Rohwert), Tabelle `_md_wellness_context` im Quick-Export. Spalten nur,
  wenn im Fenster befüllt; Skala einmal unter der Tabelle. Zeichengleich mit dem Kotlin-Port
  ErgCockpit, dessen Golden-Generatoren dieses Modul ausführen: Exportänderungen nur abgestimmt
  in beiden Apps und beiden Generatoren.

## Build und Auslieferung (Android)

- Nur mit der Flet-0.86.5-Umgebung `~/.intervalsai/build-venv` bauen (global ist 1.0.1),
  `--arch arm64-v8a`. Build-Verzeichnis `%LOCALAPPDATA%\IntervalsAI\build`.
- Signieren mit `~/.intervalsai/release-2026.keystore` (Alias `intervalsai`, SHA-256
  `47:95:49:35…`), Standard in `build_and_sign.py`. Passwort nur über
  `INTERVALS_KEYSTORE_PASS` bzw. Eingabe, nie in Dateien; an apksigner nur als `env:`.
- Schlüsselrotation: 1.4.1 (14.11.) ging debug-signiert hinaus. Seit 1.5.0 signiert
  `build_and_sign.py` mit Lineage Debug → release-2026 (`~/.intervalsai/rotation-debug-to-2026.lineage`,
  wird einmalig angelegt; Lineage und `~/.android/debug.keystore` aufbewahren). Android ≥ 13
  prüft den Release-Schlüssel, ältere Geräte den Debug-Schlüssel.
- Falle: Flets `app-release.apk` ist schon debug-signiert; nie ohne `sign_apk` ausliefern.
- Version: `android_app/pyproject.toml` (`version`, `build_number` = versionCode) und
  `android_app/config.py` (`VERSION`) gemeinsam erhöhen. 1.5.0 = versionCode 5.
- Update nur per `adb install -r`, nie deinstallieren (Daten liegen app-privat).
- `android:allowBackup` setzt Flet 0.86.5 nicht; es gilt der Android-Standard (Auto
  Backup an). Bewusst so belassen: keine Manifest-Nachbearbeitung im Build.
