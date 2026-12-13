# Optimierungs- & Audit-Bericht: Intervals.icu $\to$ Google Drive / NotebookLM Sync (`IntervalsAI`)

**Datum:** 14.11.2026  
**Geprüfte Komponenten:**
- Gemeinsame Analyse-, API- und Export-Kernmodule (`intervals_analysis.py`, `intervals_api.py`, `training_plan.py`, `export_support.py`, `secure_store.py`)
- Desktop-Anwendung (`intervalls_history_ai.py`, Tkinter)
- Android-/Flet-Anwendung (`android_app/`, Flet `0.86.5` / Flutter `3.44.8`)
- Test-Suites (`test_intervals_analysis.py`, `test_training_plan.py`, `test_parity.py`, `android_app/test_mobile_app.py`)

---

## Paket 1: Gründlicher Code- & Berechnungs-Check (Audit)

### 1.1 Sportwissenschaftliche Berechnungen, Formeln & Zeitreihen-Verarbeitung

#### A. Kritischer Schema-Konflikt bei der Zeitreihen-Verdichtung (`condense_series` / `_md_series_profile`)
- **Befund:** `downsample_series()` und `downsample_pace_series()` erzeugen Datenpunkte mit den Schlüsseln `{"t_min", "avg_w", "avg_hr", "avg_cad"}` bzw. `{"t_min", "pace_sec_per_km", "avg_hr", "avg_cad"}`. Die nachgelagerten Funktionen `condense_series()` und `_md_series_profile()` lasen jedoch ausschließlich `{"t", "w", "hr", "pace"}` aus. Dadurch wurden Zeitstempel auf `0` gesetzt und Leistungs-/Pace-/HF-Werte im verdichteten Verlaufsprofil als leer (`None`) verworfen.
- **Korrektur (`intervals_analysis.py`):** Einführung des Normalisierers `_normalize_series_point(p)`, der sowohl das Downsampling-Schema (`t_min`, `avg_w`, `avg_hr`, `pace_sec_per_km`) als auch das Kurzschema (`t`, `w`, `hr`, `pace`) verlustfrei abbildet.

```python
# Vorher (intervals_analysis.py)
t_start = chunk[0].get("t", 0)
w_vals = [p["w"] for p in chunk if p.get("w") is not None]
hr_vals = [p["hr"] for p in chunk if p.get("hr") is not None]

# Nachher (intervals_analysis.py)
norm_chunk = [_normalize_series_point(p) for p in chunk]
t_start = norm_chunk[0].get("t") or 0
w_vals = [p["w"] for p in norm_chunk if _is_num(p.get("w"))]
hr_vals = [p["hr"] for p in norm_chunk if _is_num(p.get("hr")) and p["hr"] > 0]
```

#### B. Aerobe Entkopplung ($Pw:HR$ / $Pa:HR$) & Efficiency Factor ($\text{EF} = \text{NP}/\text{HF}$)
- **Befund 1 (Doppelte Rundung):** In `compute_pacing_segments()` wurde `ef` pro Quartil zunächst auf 2 Nachkommastellen gerundet (`round(np_w / avg_hr, 2)`) und anschließend aus den bereits gerundeten Werten die Entkopplung `(ef_2nd - ef_1st) / ef_1st * 100` berechnet. Bei typischen EF-Werten um `1.50–2.00` führte dies zu Abweichungen von bis zu $\pm 0{,}5\,\%$ gegenüber der exakten Intervals.icu-Berechnung.
- **Befund 2 (Sensor-Aussetzer `0 bpm` / Rollphasen `0 rpm`):** Einzelne Nullwerte der Herzfrequenz (`0 bpm` bei Brustgurt-Aussetzern) oder Trittfrequenz (`0 rpm` im Freilauf) wurden in Quartils-, Intervall- und Downsampling-Mittelwerte eingerechnet und drückten die Durchschnitts-HF künstlich nach unten (wodurch $\text{EF} = \text{NP}/\text{HF}$ künstlich anstieg).
- **Korrektur (`intervals_analysis.py`):**
  1. In `compute_pacing_segments()`, `_append_effort()`, `_append_pace_effort()`, `downsample_series()` und `downsample_pace_series()` werden für Herzfrequenz und Trittfrequenz strikt nur positive numerische Messwerte (`_is_num(h) and h > 0` bzw. `_is_num(c) and c > 0`) gemittelt.
  2. `decoupling_pct` wird aus dem ungerundeten `raw_ef = np_w / avg_hr_exact` berechnet; erst für die Darstellung wird `ef` auf 2 Nachkommastellen gerundet.

```python
# Vorher (compute_pacing_segments in intervals_analysis.py)
hr_valid = [h for h in q_hr if h is not None and h > 0]
avg_hr = round(sum(hr_valid) / len(hr_valid), 1) if hr_valid else None
ef = round(np_w / avg_hr, 2) if (np_w and avg_hr) else None
# ...
decoupling = round((ef_2nd - ef_1st) / ef_1st * 100, 1)

# Nachher (compute_pacing_segments in intervals_analysis.py)
hr_valid = [h for h in q_hr if _is_num(h) and h > 0]
avg_hr_exact = (sum(hr_valid) / len(hr_valid)) if hr_valid else None
avg_hr = round(avg_hr_exact, 1) if avg_hr_exact else None
raw_ef = (np_w / avg_hr_exact) if (np_w and avg_hr_exact) else None
ef = round(raw_ef, 2) if raw_ef is not None else None
# ...
decoupling = round((ef_2nd - ef_1st) / ef_1st * 100, 1)  # nutzt ungerundetes raw_ef
```

#### C. Numerische Typ-Sicherheit (`_is_num` & `safe_cast`)
- **Befund:** In Python gilt `isinstance(True, int) == True` sowie `isinstance(float("nan"), float) == True`. Dadurch konnten boolesche Flags oder `NaN`/`inf`-Werte aus JSON-Payloads in Summen- und Durchschnittsberechnungen gelangen.
- **Korrektur (`intervals_analysis.py`):** Einführung von `_is_num(val)` (`isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(val)`) und Härtung von `safe_cast()`.

#### D. Falsy-Zero-Fehler (`0` vs. `None`) bei Ruhetagen, Schlaf, Stress & Polarisations-Index
- **Befund:** An mehreren Stellen wurde `val = a or b` statt einer expliziten `is not None`-Prüfung verwendet:
  - `extract_wellness()`: `sleep_secs = w.get("sleepSecs") or w.get("sleep_seconds")` verwarf `sleepSecs = 0`.
  - `_md_zone_distribution()`: `pol = zd.get("polarization_index") or zd.get("polarization_index_pct")` gab bei `0.0` den String `"—"` statt `"0.0"` aus.
  - `_md_recent_activities()`, `build_quick_markdown()`, `_md_multi_activity_summary()`: Einheiten oder Ruhetage mit `TSS = 0` wurden durch `if a.get("tss_load"):` bzw. `a.get("tss_load") or a.get("icu_training_load")` unterdrückt oder als `"—"` statt `0` ausgegeben.
  - `_md_wellness_summary()`: Metriken wie `stress_mean = 0.0` wurden durch `if m.get("stress_mean"):` ausgelassen.
- **Korrektur (`intervals_analysis.py`):** Konsequente Umstellung auf explizite `is not None`-Prüfungen.

#### E. Fehlende `CTL` / `ATL` / `TSB` am letzten Kalendertag eines Monats & `"None"`-Strings
- **Befund:** `build_load_balance()` und `aggregate_wellness_monthly()` nahmen pauschal den letzten Kalendertag des Monats (`records[-1]`), um `ctl_end`, `atl_end` und `tsb_end` zu bestimmen. Wenn für den letzten Tag des Monats zwar ein Wellness-Eintrag (z. B. Gewicht/HRV), aber noch kein `ctl`-Wert vorlag, wurden `ctl_end = None` gesetzt und im Markdown-Bericht wörtlich `CTL None · ATL None · TSB None` ausgegeben.
- **Korrektur (`intervals_analysis.py`):** Rückwärtssuche nach dem letzten Datensatz des Monats mit `ctl_fitness is not None` sowie sichere Formatierung (`—` statt `"None"`).

#### F. Schutz vor `ZeroDivisionError` & `TypeError` in Randfällen
- **`_md_reference_context()` (`intervals_analysis.py`):** Division `own / best` gegen `best <= 0` und `own <= 0` abgesichert.
- **`_format_absolute()` (`training_plan.py`):** Vergleich `if a > b:` bei Zonen-Targets (`units in ZONE_UNITS`) gegen unvollständige API-Payloads (`start=None` oder `end=None`) abgesichert.
- **`QuickView._render_activity_cards()` (`android_app/ui/quick_view.py`):** Lauf-Pace wurde zuvor mit `analysis.fmt_duration(pace)` formatiert (was Sekunden unter 1 Stunde auf ganze Minuten rundete, z. B. `4:30/km` $\to$ `4min/km`). Korrigiert auf `analysis._fmt_pace(pace)` (`4:30/km`).

---

### 1.2 API-, Auth- & Cache-Robustheit

| Bereich | Gefundene Schwachstelle | Umgesetzte Lösung |
| :--- | :--- | :--- |
| **Google Drive OAuth (`401`)** | Wenn ein Access-Token trotz Ablauf-Puffer serverseitig widerrufen wurde oder während eines längeren Sync-Laufs mit HTTP `401` fehlschlug, brach `_request()` ohne Token-Refresh ab. | `GDriveSyncService._request()` fängt HTTP `401` ab, erneuert das Token einmalig über `self._refresh_token()` und wiederholt den Request nahtlos. |
| **Google Drive Ordner-Auflösung** | Bei jedem einzelnen Datei-Upload innerhalb eines Sync-Laufs wurde der Zielordner erneut per API abgefragt; zudem fehlte die Unterstützung einer direkten `gdrive_folder_id`. | `sync_files()` löst den Zielordner nur **einmal pro Batch** auf (oder nutzt direkt die konfigurierte `gdrive_folder_id`) und übergibt `folder_id` an `upsert_file()`. |
| **Intervals.icu Power-Curve (`404`)** | `IntervalsApp._fetch_power_curve_only()` im Desktop-Client nutzte noch einen eigenen Retry-Loop, der auch bei HTTP `404` (Einheit ohne Power-Stream, z. B. Lauf) mehrfach wartete und wiederholte. | Delegiert bei aktiver Session direkt an `self.api_service.fetch_power_curve_only()`, das bei HTTP `404` sofort `None` liefert. |
| **Cache-Hygiene (`intervals_history_cache.json`)** | Der Desktop-Bulk-Sync (`_run_bulk_task`) hing neue Aktivitäten samt `power_timeseries` und `pace_timeseries` direkt an den JSON-Cache an, was die Cache-Datei unnötig aufblähte. | Nutzt nun wie die Mobile-App `export_support.upsert_cache_activities(cached_activities, new_activities)` – entfernt Zeitreihen-Rohdaten vor dem Persistieren, dedupliziert nach `id` und sortiert absteigend nach Datum. |

---

## Paket 2: GUI-Analyse & Re-Design (Entschlackung & No-Scroll-Layout)

Sowohl die **Desktop-Oberfläche (`intervalls_history_ai.py`, Tkinter)** als auch die **Android-/Flet-App (`android_app/ui/`)** wurden nach denselben vier UX-Prinzipien überarbeitet:

### 2.1 Single-Viewport / Zero-Scroll im Hauptfenster
- **Kompakte Kopfzeile mit Verbindungs-Pills:** Statt mehrzeiliger Banner zeigt eine einzeilige Header-Bar den Live-Status für **Intervals.icu** (`🟢 Intervals.icu` / `🟢 ICU` vs. `⚪ ICU fehlt`) und **Google Drive / Export** (`🟢 Google Drive` / `📁 Export`).
- **Kompakte Steuerleiste:** Zeitraum- bzw. Anzahl-Auswahl (`Letzte 5 / 10 / 15` im Tab *Heute*, `1 Monat / 3 Monate / 6 Monate / 1 Jahr` im Tab *Historie*), Wellness-Schalter und Lade-/Sync-Aktionen sind horizontal gruppiert.
- Alle primären Bedienelemente (Status-Pills, Zeitraumauswahl, Aktions-Buttons, kompakte Aktivitätstabelle und 1-Zeilen-Statusleiste mit Fortschrittsbalken) passen ohne vertikales Scrollen des Hauptfensters auf einen Blick in den Viewport.

### 2.2 Progressive Disclosure (Konsequentes Auslagern)
- **Trennung von täglicher Nutzung und einmaliger Konfiguration:** API-Key, Athlete-ID, Google-Drive-OAuth, Zielordner-Name sowie die optionale **Google-Drive-Ordner-ID (`gdrive_folder_id`)**, Trainingsplan-Vorausschau und JSON-Export-Schalter liegen vollständig im Tab **„⚙ Einstellungen“**.
- **Einklappbares Panel für manuelle Profil-Rückfallwerte:** Da Gewicht, FTP, LTHR und Schwellenpace automatisch tagesaktuell aus Intervals.icu bezogen werden, sind die manuellen Rückfallfelder (`Max HR`, `Alter`, `VO2max`) standardmäßig eingeklappt (`▸ 👤 Manuelle Profil-Rückfallwerte anzeigen`) und nehmen im Einstellungs-Tab keinen Platz mehr weg.

### 2.3 Eindämmung der Log-Flut
- **1-Zeilen-Statusleiste + schlanker Fortschrittsbalken:** Im Hauptbereich zeigt eine einzeilige Statusanzeige (`lbl_status` / `status_text`) zusammen mit einem 4–6 px hohen Fortschrittsbalken den aktuellen Arbeitsschritt an.
- **Einklappbares Protokoll-Accordion (`▸ Details / Protokoll anzeigen`):** Das ausführliche Konsolen-/Debug-Protokoll ist standardmäßig eingeklappt und lässt sich bei Bedarf per Klick ein- und ausblenden.

### 2.4 Kompakte Informationsdichte & Tabellen-Struktur
- **2-Spalten-Aktions-Grid:** Primäre Aktionen (`⚡ Nach dem Training` + `📤 Auswahl exportieren` sowie `📅 Trainingsplan` + `☁ Drive / 💾 Teilen`) sind nebeneinander in einem 2-Spalten-Raster angeordnet.
- **Kompakte Aktivitätstabelle statt großer Einzelkarten:**
  - Feste Tabellenkopfzeile + einzeilige Aktivitätszeilen mit festem Spaltenraster:
    - **Auswahl-Checkbox**
    - **Datum** (`TT.MM.` + Sportart-Icon `🚴`/`🏃`)
    - **Titel / Typ** (mit Ellipsis bei Überlänge)
    - **Dauer** (`fmt_duration`)
    - **Wert** (`NP` in Watt bzw. Lauf-Pace `/km`)
    - **TSS** (Trainingsbelastung, inkl. `0` bei lockeren/kurzen Einheiten)
    - **Sync-Status-Badge** (`✓ Sync` in Grün für bereits exportierte Einheiten vs. `Neu` in Blau)
    - **Kompakt-Buttons** für `🔬` (Tiefenanalyse-Schalter) und `⚙` (Kontext-Kommentar)

---

## Paket 3: Android-Build & Verifikation

### 3.1 Automatisierte Test-Suite
Alle **324 Unit-, Integrations- und Paritätstests** laufen fehlerfrei durch:
```text
$ python -m pytest test_intervals_analysis.py test_training_plan.py test_parity.py android_app/test_mobile_app.py -q
324 passed
```
Darunter befinden sich neue Regressionstests für:
- `test_condense_series_accepts_downsampled_keys_and_ignores_zero_hr`
- `test_compute_pacing_segments_uses_unrounded_ef_for_decoupling`
- `test_falsy_zero_values_preserved_in_wellness_and_markdown`
- `test_load_balance_and_monthly_wellness_handle_missing_last_day_ctl`
- `test_gdrive_request_refreshes_token_once_on_401`
- `test_mobile_layout_fits_xiaomi_17_hyperos_viewport` (Verifikation für Xiaomi 17 / HyperOS `1220×2656 @ 520 dpi`)

### 3.2 Status des Android-Builds (`IntervalsAI.apk`)
- **Build-System:** Flet `0.86.5` / Flutter `3.44.8` (`android_app/prepare_bundle.py` & `android_app/build_and_sign.py`)
- **Behobener Build-Blocker (`android_app/pyproject.toml`):** Neuere Releases auf `pub.dev` von `shared_preferences_android` (`>= 2.5.0`) und `jni_flutter` (`>= 1.0.4`) setzen `package:jni ^1.1.0` voraus (`JniVersionCheck(1, 1)`), während das Flet-`0.86.5`-Build-Template `jni = 1.0.0` erzwingt. Durch Hinterlegen von `[tool.flet.flutter.pubspec.dependency_overrides]` (`shared_preferences_android = "2.4.28"`, `jni_flutter = "1.0.3"`) in `android_app/pyproject.toml` kompiliert der Gradle-Release-Build (`assembleRelease`) wieder fehlerfrei.
- **Ziel-Architektur:** `arm64-v8a`
- **Geprüfter Python-Payload in der APK (`verify_payload`):**
  - **22 Module (22 zu `.pyc` kompiliert)**, keine Testdateien (`test_*`), keine Zugangsdaten (`client_secrets.json`), keine Dubletten.
  - Enthaltene Kernmodule: `app_log.py`, `app_paths.py`, `export_support.py`, `intervals_analysis.py`, `intervals_api.py`, `secure_store.py`, `training_plan.py` sowie `main.py`, `config.py`, `services/` (5 Dateien) und `ui/` (8 Dateien).
- **Dateigröße & Signatur-Prüfung:** `61,4 MB` (`64.431.989 Bytes`), `apksigner verify` erfolgreich (`APK Signature Scheme v2: true`).
- **Ausgabepfad der fertigen APK:**
  `c:\Python\intervalls_abruf_final\release\IntervalsAI.apk`

### 3.3 Hinweise zur Installation auf Android
1. **Direkt per USB (`adb`):**
   ```powershell
   adb install -r "c:\Python\intervalls_abruf_final\release\IntervalsAI.apk"
   ```
2. **Manuell auf dem Smartphone:**
   - Die Datei `release/IntervalsAI.apk` auf das Smartphone übertragen (z. B. via USB-Kabel oder Google Drive) und im Dateimanager antippen (*„Installation aus unbekannten Quellen zulassen“* bestätigen).
   - *Hinweis bei bestehenden Installationen:* Falls auf dem Zielgerät bereits eine ältere Version installiert ist, die mit einem abweichenden privaten Keystore signiert wurde (`~/.intervalsai/release.keystore`), kann die neu gebaute APK mit gesetztem `$env:INTERVALS_KEYSTORE_PASS` über `python android_app/build_and_sign.py` mit demselben Release-Schlüssel signiert werden, um ein In-Place-Update ohne Deinstallation durchzuführen.
