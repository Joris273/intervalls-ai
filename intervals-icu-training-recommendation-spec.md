# Technische Spezifikation: Algorithmische Trainingssteuerung & Tägliche Handlungsempfehlungen via Intervals.icu API

**Dokument-ID:** SPEC-TRAINING-ENGINE-INTERVALS-01  
**Version:** 1.0 (Produktionsreife Spezifikation)  
**Zielgruppe:** Senior Software Engineer / Coding-Agent (Backend & Decision Engine)  
**Systemkontext:** REST-API-Integration mit Intervals.icu zur vollautomatischen Generierung täglicher, evidenzbasierter Trainings- und Pacing-Entscheidungen für den Straßenradsport.  
**Physiologischer Referenzrahmen:** 3:1-Blockperiodisierung, 3-Zonen-TID (Seiler) & 7-Zonen-Power-Modell (Coggan), Banister-Impulse-Response, Vagus-gestützte autonome Erholungssteuerung.

---

## 1. Trainingsphilosophie & Grundprinzipien

### 1.1 Intensitätsverteilung: Das Zonen-Dualismus-Problem
Die algorithmische Trainingssteuerung unterscheidet strikt zwischen der metabolischen 3-Zonen-Klassifikation nach Stephen Seiler (Steuerungs- und Polarisationsebene) und dem mechanisch-funktionellen 7-Zonen-Modell nach Andrew Coggan (Workoutexekution im ERG-Modus) [Domain_02_Physiologie_Periodisierung.md, intervals_icu_zwift_radsport_syntax_notebook_quelle.md].

#### Mapping-Matrix der Zonenmodelle
| Seiler-Zone | Physiologische Begrenzung | Laktat (mmol/l) | RPE (1–10) | Sprechtest | Coggan-Zonen (7-Zonen-Modell) | % FTP-Bereich | % LTHR-Bereich |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Z1 (LIT)** | Unterhalb VT1 / LT1 | < 2,0 | 1–3 | Volle Sätze, Nasenatmung | **Z1** (Active Recovery)<br>**Z2** (Endurance) | $\le 55\,\%$<br>$56–75\,\%$ | $< 68\,\%$<br>$69–83\,\%$ |
| **Z2 (MIT)** | Zwischen VT1 und VT2 (MLSS/CP) | 2,0–4,0 | 4–7 | Kurze Sätze, fordernd | **Z3** (Tempo)<br>**Sweet Spot** (Band)<br>**Z4** (Threshold) | $76–90\,\%$<br>$88–94\,\%$<br>$91–105\,\%$ | $84–94\,\%$<br>$93–97\,\%$<br>$95–105\,\%$ |
| **Z3 (HIT)** | Oberhalb VT2 / LT2 (unkompensiert) | > 4,0 | 8–10 | Einzelwörter / Keuchen | **Z5** (VO2max)<br>**Z6** (Anaerobic Capacity)<br>**Z7** (Neuromuscular) | $106–120\,\%$<br>$121–150\,\%$<br>$> 150\,\%$ | $> 106\,\%$<br>nicht valide<br>nicht valide |

*Quellen: Domain_01_Leistungsmetriken.md (§1.4), Domain_02_Physiologie_Periodisierung.md (§1.2, §1.3).*

#### Das fundamentale Zähl-Artefakt (Session-Count vs. Time-in-Zone)
Ein Softwaresystem zur Trainingssteuerung darf niemals Session-Count und Time-in-Zone (TIZ) vermischen [Domain_02_Physiologie_Periodisierung.md]:
1. **Steuerung (Ex-ante):** Erfolgt über den **Session-Count** (primäres Ziel der Einheit). Pro Standard-Woche dürfen maximal zwei Schlüsseleinheiten (Z2/Z3-Sessions) eingeplant werden (Verhältnis ca. 70/30 bis 80/20 Sessions) [workflow-steuerung-und-routinen-v7.md].
2. **Kontrolle (Ex-post):** Erfolgt rein über die akkumulierte **TIZ**. Für Ausdauer- und Alpenmarathon-Athleten gilt das **Pyramidale Modell (PYR)** mit $\ge 80\,\%$ der Gesamtzeit in Seiler-Z1, $10–15\,\%$ in Seiler-Z2 und $3–5\,\%$ in Seiler-Z3 als primäre Zielarchitektur [Domain_02_Physiologie_Periodisierung.md].
3. **Schwellen-Warnung:** Wenn die TIZ in Seiler-Z2 über $\ge 3$ Wochen mehr als $15\,\%$ der Gesamttrainingszeit beträgt, liegt ein unerwünschter Grauzonen-Drift vor, der die autonome Erholung überproportional belastet [Domain_02_Physiologie_Periodisierung.md §1.5].

---

### 1.2 Physiologische Adaptionsmechanismen
Das System steuert über vier distinkte physiologische Reizpfade [Domain_01_Leistungsmetriken.md, Domain_02_Physiologie_Periodisierung.md]:

1. **Mitochondriale Biogenese & Kapillarisierung (Z1/Z2 nach Coggan):**  
   - *Mechanismus:* Aktivierung der AMP-aktivierten Proteinkinase (AMPK) und des Calcium/Calmodulin-Signalwegs führt zur Hochregulation von PGC-1α (Peroxisome proliferator-activated receptor gamma coactivator 1-alpha).  
   - *Effekt:* Erhöhung der Kapillardichte, Vergrößerung des mitochondrialen Netzwerks, Steigerung der Fettoxidationsrate und intramuskuläre Glykogeneinsparung.  
   - *Reizdauer:* Mindestens 60–120 Minuten im stabilen Steady-State ($Pw:HR < 3\,\%$) [Domain_01_Leistungsmetriken.md §3.3].

2. **Laktat-Shuttling & Transporter-Upregulation (Schwelle & Over-Unders):**  
   - *Mechanismus:* Ausbildung der Monocarboxylat-Transporter MCT-1 (Import von Laktat in oxidative Typ-I-Fasern zur terminalen Oxidation) und MCT-4 (Export von Laktat und Protonen aus glykolytischen Typ-II-Fasern).  
   - *Effekt:* Verschiebung der zweiten ventilatorischen Schwelle (VT2 / MLSS) nach rechts; Beseitigung der zellulären Azidose unter fortdauernder aerober Belastung.  
   - *Reizcharakter:* Blöcke à 12–25 min an der Schwellenkante oder Over-Unders (z. B. 2 min @ $90\,\%$ FTP / 1 min @ $106\,\%$ FTP) [Domain_02_Physiologie_Periodisierung.md §2.2].

3. **Kardiovaskuläre Decke & Schlagvolumen ($\text{VO}_2\text{max}$):**  
   - *Mechanismus:* Maximierung der Dehnung des linken Ventrikels am Punkt der maximalen Sauerstoffaufnahme zur Vergrößerung des enddiastolischen Volumens (Schlagvolumen $SV$).  
   - *Effekt:* Anhebung des maximalen Herzzeitvolumens ($Q = SV \times HF$).  
   - *Zielmetrik:* Akkumulation von $8–16$ Minuten Netto-TIZ bei $> 90\,\% \text{VO}_2\text{max}$ (erreicht über $4\times 4$ min lang oder $30/15$-Mikrointervalle nach Rønnestad) [Domain_02_Physiologie_Periodisierung.md §2.1].

4. **Neuromuskuläre Kraftausdauer & Drehmomenthärte (K3 Low-Cadence):**  
   - *Mechanismus:* Hohe tangentiale Pedalkraft bei niedriger Trittfrequenz ($50–65$ rpm) zwingt das ZNS zur Rekrutierung von Typ-IIa-Muskelfasern bei rein aeroben Flussraten.  
   - *Effekt:* Erhöhung der mechanischen Ermüdungswiderstandsfähigkeit (*Fatigue Resistance*) am spezifischen Kletterlimit [Domain_02_Physiologie_Periodisierung.md §2.2, workflow-steuerung-und-routinen-v7.md].

---

### 1.3 Erholungssteuerung & Autonome Vagus-Modulation
Die Dosis-Wirkungs-Beziehung wird nicht über den geplanten Trainingsstress bestimmt, sondern über die biologische Verarbeitungsfähigkeit des autonomen Nervensystems (ANS) [Domain_02_Physiologie_Periodisierung.md §5.2]:

- **Vagale Aktivität (Parasympathikus):** Quantifiziert über die Zeitbereichsmetrik **rMSSD** (Root Mean Square of Successive Differences) im 7-Tage-Mittel.
- **Smallest Worthwhile Change (SWC):** Die individuelle Schwankungsbreite berechnet sich als:
  $$\text{SWC} = 0{,}5 \times \text{SD}_{30\text{d}}(\text{rMSSD})$$
  Ein Abfall des rMSSD um mehr als $1{,}0 \times \text{SD}$ unter die 30-Tage-Baseline signalisiert eine sympathische Überlastung oder eine unvollständige vegetative Homöostase [Domain_02_Physiologie_Periodisierung.md §5.2].
- **Ruheherzfrequenz (RHR):** Ein morgendlicher Anstieg von $\ge +3$ bis $+5$ bpm über die 30-Tage-Baseline über mehrere Tage bestätigt die kardiovaskuläre Erschöpfung [Domain_02_Physiologie_Periodisierung.md §5.2].

#### Dissoziationsmuster (Leistung vs. Herzfrequenz vs. RPE)
Die App muss zwingend die trizyklische Entkopplung von externer Last (Watt), interner Last (HF) und subjektiver Wahrnehmung (RPE) scannen:

| Muster | Leistung | Herzfrequenz | RPE | Physiologische Diagnose | Algorithmische Konsequenz |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **A (Homöostase)** | Soll | Soll | Soll | Normaler, belastungsverträglicher Zustand. | Plan wie vorgesehen ausführen [Domain_02_Physiologie_Periodisierung.md §5.3]. |
| **B (Sympathisch)** | Soll / $\downarrow$ | $\uparrow 5–10$ bpm | $\uparrow$ | Akute Ermüdung, Dehydratation, Infekt, Schlafmangel. | Intensität streichen, 24–48 h Z1 Active Recovery [Domain_02_Physiologie_Periodisierung.md §5.3]. |
| **C (Paradoxe Bradykardie)** | $\downarrow\downarrow$ (> 8 %) | $\downarrow 8–15$ bpm | $\uparrow\uparrow$ (Maximal) | **Vegetative Erschöpfung / NFOR-Verdacht!** Kardiovaskulärer Antrieb blockiert. | **NOT-AUS:** Sofortiger Abbruch! Mind. 48–72 h Sportruhe [Domain_02_Physiologie_Periodisierung.md §5.3, §5.4]. |
| **D (Kardialer Drift)** | Soll | Steigt stetig | $\uparrow$ | $Pw:HR > 5\,\%$: Mangelnde Durability, Hitze, Glykogenmangel. | Fueling nachbessern; bei Wiederholung Z2-Volumen ausbauen [Domain_01_Leistungsmetriken.md §3.3]. |
| **F (Superkompensation)**| $\uparrow$ | Soll / $\downarrow$ | $\downarrow$ | Optimale neuromuskuläre Frische nach Deload. | Freigabe für Schwellentest oder Schlüsseleinheit [Domain_02_Physiologie_Periodisierung.md §5.3]. |

---

### 1.4 Do's & Don'ts der Trainingssteuerung

#### DO'S (Harte Systempflichten)
1. **Reizdichten-Schranke:** Maximal **zwei muskulär fordernde Schlüsseleinheiten** (Schwelle, VO2max, K3-Drehmoment) pro Kalenderwoche planen [workflow-steuerung-und-routinen-v7.md].
2. **72-Stunden-Puffer:** Zwischen hochintensiven K3-Drehmomentblöcken ($\ge 40$ Nm) und Schwellenreizen müssen mindestens **72 Stunden Erholungsabstand** liegen [workflow-steuerung-und-routinen-v7.md].
3. **Puls-Deckelung (Margin of Safety):** Bei Intervallen mit Fließgleichgewicht schützt ein HF-Cap vor unbemerktem Abgleiten in Zone 5:
   - `SUSTAINED-SWEET-SPOT`: **Strikter HF-Cap bei 142 bpm** (ca. $97\,\%$ LTHR) [workflow-steuerung-und-routinen-v7.md].
   - `THRESHOLD-TTE`: **Strikter HF-Cap bei 144 bpm** (ca. $98{,}6\,\%$ LTHR) [workflow-steuerung-und-routinen-v7.md].
4. **Misch-Protokoll gegen ERG-Lag:** Intervalle werden immer in den ersten $60–120$ Sekunden im reinen ERG-Modus nach Watt angefahren, bevor die Herzfrequenz-Regelung greift, um künstliche Überschwinger ($> 300$ W) bei kaltem Puls zu verhindern [workflow-steuerung-und-routinen-v7.md].
5. **Autonome Marker haben Vorrang vor Modellen:** Zeigen HRV und RHR ein rotes Signal, überstimmen sie jedes geplante TSB-Modell oder Workout bedingungslos [Domain_01_Leistungsmetriken.md §2.5, Domain_02_Physiologie_Periodisierung.md §5.2].

#### DON'TS (Strikte Abbruchkriterien)
1. **Kein automatisches HF-Cap bei K3 oder VO2max:** K3 wird rein über Watt und Trittfrequenz ($65$ rpm) gesteuert. Ein HF-Cap würde die Pedalkraft zerschneiden und den Rekrutierungsreiz zerstören [workflow-steuerung-und-routinen-v7.md].
2. **Keine Back-to-Back Schlüsseleinheiten:** Zwei schwere Qualitätstage an aufeinanderfolgenden Tagen (z. B. Di + Mi) sind für diesen Athletentyp strikt verboten [workflow-steuerung-und-routinen-v7.md].
3. **Kein Nachholen verpasster Einheiten:** Fällt eine Schlüsseleinheit aus, verfällt sie ersatzlos. Es wird niemals eine Einheit in den Ruhetag oder in die Deload-Woche nachgeschoben [workflow-steuerung-und-routinen-v7.md].
4. **Keine Volumen-Kompensation unter der Woche:** Das Wochentags-Zeitbudget von Montag bis Samstag ist auf **strikte 60 Minuten** (Ausnahme: Z2 max. 75–90 min) und am Sonntag auf **maximal 120 Minuten** gedeckelt [workflow-steuerung-und-routinen-v7.md].
5. **Kein Training bei Schlafmangel oder Alkohol:** Bei $< 6{,}0$ Stunden Schlaf oder Alkoholkonsum in den letzten 24 Stunden ist jede HIIT-, K3- oder Schwelleneinheit untersagt [workflow-steuerung-und-routinen-v7.md].

---

## 2. 3:1-Mesozyklus (3 Belastungs- + 1 Deload-Woche)

### 2.1 Exakter Aufbau der Progressionswochen (W1–W3) und Deload (W4)
Das Periodisierungsmodell folgt dem 3:1-Prinzip (3 Belastungswochen mit stetiger Progression, gefolgt von einer radikalen Regenerationswoche) [Domain_02_Physiologie_Periodisierung.md §3.4]. 

**Wichtigstes Konstruktionsprinzip:** Progression wird **niemals über mehr Volumen (Trainingszeit)** erzeugt, sondern ausschließlich über die **Time-in-Zone (TIZ)** der Zielintervalle und die Erhöhung des gewichteten Intensitätsfaktors (IF) [workflow-steuerung-und-routinen-v7.md].

#### Progressions-Matrix des 3:1-Mesozyklus (Beispiel: Threshold TTE & K3)
| Zykluswoche | Phase | Ziel-TSS | Ziel-CTL | Ziel-TSB | Wöchentliche Ramp Rate | Struktur der Schlüsseleinheiten (TIZ) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Woche 1** | Einführung | $310–330$ | $+3{,}0$ | $+1$ bis $-5$ | $+3{,}0$ CTL/Woche | **Di:** Threshold $3\times 10$m ($30$m TIZ @ $98\,\%$ FTP)<br>**Sa:** K3 Torque $4\times 5$m ($20$m TIZ @ $92\,\%$ FTP, $65$ rpm) |
| **Woche 2** | Aufbau | $335–355$ | $+4{,}0$ | $-2$ bis $-10$| $+4{,}0$ CTL/Woche | **Di:** Threshold $3\times 12$m ($36$m TIZ @ $98\,\%$ FTP)<br>**Sa:** K3 Torque $4\times 6$m ($24$m TIZ @ $94\,\%$ FTP, $65$ rpm) |
| **Woche 3** | Peak | $360–385$ | $+5{,}0$ | $-5$ bis $-15$| $+5{,}0$ CTL/Woche | **Di:** Threshold $2\times 22$m ($44$m TIZ @ $96–98\,\%$ FTP)<br>**Sa:** K3 Torque $3\times 9$m ($27$m TIZ @ $95\,\%$ FTP, $65$ rpm) |
| **Woche 4** | **Deload** | **$210–240$** | $-2{,}5$ | **$+5$ bis $+15$**| Negativ (Abbau) | **Di:** Threshold aktivierend $2\times 10$m ($20$m TIZ @ $92\,\%$ FTP)<br>**Do/Sa:** Reines Z2-Rollen; K3 komplett gestrichen |

*Quellen: Domain_02_Physiologie_Periodisierung.md (§3.4), mesozyklus-2-november-2026-v2.md, workflow-steuerung-und-routinen-v7.md.*

#### Verbindliche Parameter der Deload-Woche (Woche 4)
- **TSS-Reduktion:** Exakt **$-35\,\%$ bis $-45\,\%$** gegenüber dem arithmetischen Mittel der Wochen 1–3 [Domain_02_Physiologie_Periodisierung.md §3.4].
- **Volumenreduktion:** $-30\,\%$ bis $-40\,\%$ der Trainingszeit (z. B. von ca. 6h auf 4h) [Domain_02_Physiologie_Periodisierung.md §3.4].
- **Frequenz:** Mindestens **$80\,\%$ der Trainingstage beibehalten** (z. B. weiterhin 5 Einheiten fahren, diese aber auf $30–45$ min kürzen), um neuromuskuläre Trägheit zu verhindern [Domain_02_Physiologie_Periodisierung.md §3.4, §4.1].
- **Intensitätserhalt:** Die Intensität prozessualer Spitzen wird erhalten, aber das Intervallvolumen wird halbiert (z. B. statt $44$ min Schwellen-TIZ nur $20$ min) [Domain_02_Physiologie_Periodisierung.md §3.4].

---

### 2.2 Erkennungs- und Trigger-Regeln für die App (State-Machine)

Die App muss zu jedem Berechnungszeitpunkt $t$ deterministisch feststellen, in welcher Phase des Mesozyklus sich der Athlet befindet und ob ein Deload fällig oder vorzeitig zu erzwingen ist.

```
State Machine: [Woche 1: Einführung] -> [Woche 2: Aufbau] -> [Woche 3: Peak] -> [Woche 4: Deload]
```

#### Erkennungslogik anhand der letzten 28 Tage Historie
1. **Suche nach dem letzten Deload-Anker:**  
   Scanne die letzten $28$ Tage in 7-Tage-Schiebefenstern rückwärts. Ein abgeschlossener Deload ist definiert als:
   $$\text{Woche } D: \quad \text{TSS}_D \le 0{,}65 \times \text{Mittel}(\text{TSS}_{D-1}, \text{TSS}_{D-2}) \quad \land \quad \text{TSB}_{\text{Ende}} \ge +5$$
2. **Zykluswochen-Bestimmung:**  
   Sei $\Delta d$ die Anzahl der Tage seit dem letzten Tag des erkannten Deloads:
   - $\Delta d \in [1, 7]$: **Woche 1 (Einführung)**
   - $\Delta d \in [8, 14]$: **Woche 2 (Aufbau)**
   - $\Delta d \in [15, 21]$: **Woche 3 (Peak)**
   - $\Delta d \ge 22$: **Woche 4 (Regulärer Deload ausgelöst!)**

#### Außerplanmäßige Trigger (Erzwungener Deload vor Woche 4)
Die App löst sofort den Status **ERZWUNGENER DELOAD** aus, wenn mindestens eines der folgenden vier Ereignisse eintritt [Domain_01_Leistungsmetriken.md §2.9, Domain_02_Physiologie_Periodisierung.md §5.4]:
1. **Konvergente vegetative Überlastung:**  
   $$\text{rMSSD}_{7\text{d}} < \text{Baseline}_{30\text{d}} - 1{,}0 \times \text{SD} \quad \land \quad \text{RHR}_{3\text{d}} \ge \text{Baseline}_{30\text{d}} + 3\,\text{bpm} \quad \text{über } \ge 3 \text{ aufeinanderfolgende Tage.}$$
2. **Schwellenabbruch-Kaskade:**  
   Zwei aufeinanderfolgende Schlüsseleinheiten weisen ein Power-Fading von $> 8\,\%$ gegenüber der Soll-Vorgabe auf oder wurden wegen muskulärer Erschöpfung abgebrochen [Domain_02_Physiologie_Periodisierung.md §5.4].
3. **Muster C Detektion (Paradoxe Bradykardie):**  
   In einer hochintensiven Einheit lag die maximale Herzfrequenz um $\ge 8$ bpm unter dem Normalwert bei gleichzeitig maximaler subjektiver Erschöpfung ($\text{RPE} \ge 9$) [Domain_02_Physiologie_Periodisierung.md §5.3].
4. **Chronische Last-Eskalation:**  
   $$\text{Ramp Rate}_{7\text{d}} > +8{,}0 \text{ CTL/Woche über } \ge 14 \text{ Tage} \quad \lor \quad \text{TSB} < -35 \text{ über } > 5 \text{ Tage.}$$

---

## 3. Intervals.icu Daten & Schwellenwerte

### 3.1 Benötigte Endpunkte der Intervals.icu REST-API v1
Die App konsumiert folgende standardisierte Endpunkte:
- `GET /api/v1/athlete/{id}/athlete-summary`: Abruf von eFTP, aktueller CTL (`fitness`), ATL (`fatigue`), TSB (`form`), Ramp Rate und Zonengrenzen.
- `GET /api/v1/athlete/{id}/wellness{?oldest,newest}`: Tägliche Zeitreihe für `hrv` (rMSSD), `restingHR`, `sleepSecs`, `sleepScore`, `fatigue`, `soreness`, `stress`, `mood`.
- `GET /api/v1/athlete/{id}/activities{?oldest,newest}`: Abruf von `icu_training_load` (TSS), `icu_intensity` (IF), `icu_weighted_avg_watts` (NP), `icu_variability_index` (VI), `icu_efficiency_factor` (EF), `icu_decoupling` ($Pw:HR$), `icu_power_zones` (TIZ Z1–Z7).
- `POST /api/v1/athlete/{id}/events`: Schreiben des generierten Workouts als formatierter Workout-Text in den Kalender.

---

### 3.2 Metriken: Aktueller Status (Heute)

| API-Feldname | Physiologische Metrik | Optimalbereich | Warnbereich (Ermüdung) | Kritischer Bereich (Überlastung) | Algorithmische Bedeutung |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `fitness` | CTL (Chronic Training Load) | $40–85$ | Ramp Rate beachten | Stagnation bei $> 85$ ohne Entlastung | Chronisches Fundament; exponentiell geglättet über $\tau = 42$ Tage [Domain_01_Leistungsmetriken.md §2.2]. |
| `fatigue` | ATL (Acute Training Load) | Variabel je nach Phase | $> 1{,}5 \times \text{CTL}$ | $> 2{,}0 \times \text{CTL}$ | Akute Ermüdung über $\tau = 7$ Tage [Domain_01_Leistungsmetriken.md §2.3]. |
| `form` | TSB (Training Stress Balance) | **$-10$ bis $-25$** (Aufbau)<br>**$+5$ bis $+15$** (Peak/Deload) | $-25$ bis $-35$ | **$< -35$** | TSB des aktuellen Morgens basiert zwingend auf der Differenz des Vortags: $\text{TSB}_n = \text{CTL}_{n-1} - \text{ATL}_{n-1}$ [Domain_01_Leistungsmetriken.md §2.4, §2.5]. |
| `rampRate` | CTL-Ramp-Rate (7 Tage) | **$+3{,}0$ bis $+5{,}0$** | $+5{,}1$ bis $+7{,}9$ | **$\ge +8{,}0$** | Wöchentlicher Anstieg. Bei CTL $< 50$ ist bereits $> +5{,}0$ ein Warnsignal [Domain_01_Leistungsmetriken.md §2.6]. |
| `hrv` / `hrv_rmssd`| HRV rMSSD (morgens) | Innerhalb SWC ($\pm 0{,}5 \times \text{SD}_{30\text{d}}$) | $< \text{Baseline} - 1{,}0 \times \text{SD}$ | **$< \text{Baseline} - 1{,}5 \times \text{SD}$** (oder $> 40\,\%$ Absturz) | Goldstandard der autonomen Erholung; reflektiert den kardialen Vagustonus [Domain_02_Physiologie_Periodisierung.md §5.2]. |
| `restingHR` | Ruhepuls (RHR morgens) | $\text{Baseline} \pm 2$ bpm | $+3$ bis $+4$ bpm über Base | **$\ge +5$ bpm über Base** | Anstieg indiziert unzureichende kardiovaskuläre Erholung oder Infekt [Domain_02_Physiologie_Periodisierung.md §5.2]. |
| `sleepSecs` | Schlafdauer | $7{,}0–8{,}5$ Stunden ($25.200–30.600$ s) | $6{,}0–6{,}9$ Stunden | **$< 6{,}0$ Stunden** | Harte Schranke: Unter 6 Stunden sind alle K3- und Schwellenreize gesperrt [workflow-steuerung-und-routinen-v7.md]. |
| `sleepScore` | Schlafqualität (Tracker) | $75–100$ | $60–74$ | **$< 60$** | Subjektiv-physiologische Schlafarchitektur [workflow-steuerung-und-routinen-v7.md]. |
| `fatigue`, `stress` | Subjektive Wellness-Scores | $1–2$ (auf 1–5 Skala) | $3$ | **$\ge 4$ an 2 Tagen** | Subjektive Indikatoren für nicht-funktionelle Erschöpfung [Domain_02_Physiologie_Periodisierung.md §5.2]. |

---

### 3.3 Metriken: Historie (Letzte 28 Tage / 3+1 Wochen)

| Metrik | Berechnung / Herkunft | Optimaler Zielkorridor | Schwellenwert für Alarm / Intervention |
| :--- | :--- | :--- | :--- |
| **Wochen-TSS** | Summe `icu_training_load` (7 Tage) | W1: $310–330$ \| W2: $335–355$<br>W3: $360–385$ \| W4: $210–240$ | Abweichung $> \pm 15\,\%$ von der Soll-Vorgabe löst Rekalibrierung aus [Trainingsplan_2026-10-03_bis_2026-12-20.md]. |
| **Session-IF** | $\text{NP} / \text{FTP}$ (`icu_intensity`) | Z1: $< 0{,}55$ \| Z2: $0{,}60–0{,}75$<br>SST: $0{,}80–0{,}88$ \| THR: $0{,}88–0{,}94$ | $\text{IF} > 1{,}00$ bei Dauer $> 60$ min bedeutet zwingend veraltete/zu niedrige FTP [Domain_01_Leistungsmetriken.md §1.2]. |
| **Variabilitätsindex (VI)** | $\text{NP} / \text{AP}$ (`icu_variability_index`) | $\le 1{,}05$ (Rolle, Grundlagenfahrt)<br>$1{,}05–1{,}10$ (Wellige Ausfahrt) | $\text{VI} > 1{,}10$ in einer Z2-Einheit markiert mangelnde Pacing-Disziplin (Kostenüberschuss) [Domain_01_Leistungsmetriken.md §1.1.4]. |
| **Aerobe Entkopplung ($Pw:HR$)** | $\frac{\text{EF}_1 - \text{EF}_2}{\text{EF}_1} \times 100\,\%$ | **$0\,\%$ bis $+3\,\%$** (Hervorragend)<br>$+3\,\%$ bis $+5\,\%$ (Stabil) | **$> 5\,\%$** (Mangelnde Durability oder Vorermüdung). Nur valide bei Z2-Blöcken $> 45$ min [Domain_01_Leistungsmetriken.md §3.2, §3.3]! |
| **Efficiency Factor (EF)** | $\text{NP} / \overline{\text{HF}}$ (`icu_efficiency_factor`) | Trend über 6–8 Wochen steigend ($+2{,}5–5{,}0\,\%$) | Abfall um $> 5\,\%$ bei gleicher Intensität signalisiert akute Erschöpfung [Domain_01_Leistungsmetriken.md §3.1]. |
| **Seiler Z2-TIZ-Anteil** | $\sum t(\text{Z3}_{\text{Coggan}} + \text{Z4}_{\text{Coggan}}) / t_{\text{gesamt}}$ | $10\,\%$ bis max. $15\,\%$ | **$> 15\,\%$ über $\ge 3$ Wochen:** Akuter Grauzonen-Drift! Intensitätsanteil sofort drosseln [Domain_02_Physiologie_Periodisierung.md §1.5]. |
| **Foster-Monotonie** | $\overline{\text{TSS}}_{7} / \text{SD}(\text{TSS}_{7})$ | $< 1{,}5$ | **$> 2{,}0$:** Zu hohe Gleichförmigkeit der Tage; erhöhtes NFOR-Risiko trotz moderater Last [Domain_01_Leistungsmetriken.md §2.7.1]. |
| **Foster-Strain** | $(\sum \text{TSS}_{7}) \times \text{Monotonie}$ | Konform mit CTL-Niveau | Überproportionaler Anstieg indiziert pathologische Trainingsmonotonie [Domain_01_Leistungsmetriken.md §2.7.1]. |
| **Key-Workout-Abstand** | Tage seit letzter Z4-, Z5- oder K3-Session | $\ge 2$ Tage ($48$ h) für Schwelle/VO2max<br>$\ge 3$ Tage ($72$ h) für K3-Torque | **$< 48$ h:** Back-to-Back Schlüsseltraining verboten [workflow-steuerung-und-routinen-v7.md]! |

---

## 4. Entscheidungsmatrix (`WENN -> DANN`) für heute

Die Decision Engine arbeitet als linearer, kaskadierender Filterbaum. Ein Veto auf einer höheren Stufe stoppt die Prüfung und determiniert die Trainingsempfehlung für den heutigen Tag.

```
STUFE 1: Veto- & Sicherheits-Gates (Krankheit, Extreme Marker, Alkohol, Schlaf)
   └── WENN Veto ausgelöst -> DANN Ruhetag oder max. 30m Z1 Rekom.
STUFE 2: Zyklus- & Deload-Status (Woche 1-3 vs. Woche 4)
   └── WENN Deload aktiv -> DANN Nur Deload-Einheiten freigeben.
STUFE 3: Historische Reizdichte & Erholungsabstand (Letzte 72 Stunden)
   └── WENN Abstand < 48h oder Wochenlimit (2 Key Sessions) erreicht -> DANN Nur Z1/Z2 freigeben.
STUFE 4: Tägliche Readiness-Ampel (HRV, RHR, TSB, RPE)
   └── Zuweisung des finalen Workouts (Grün / Gelb / Rot).
```

### 4.1 Tabellarische Entscheidungsmatrix

| ID | Priorität | Bedingung (`WENN`) | Aktion (`DANN`) | Systembegründung & Referenz |
| :--- | :--- | :--- | :--- | :--- |
| **R4.01** | **1 (Höchste)** | Symptome unterhalb des Halses (Fieber, Schüttelfrost, Gliederschmerzen) $\lor$ Impfung $< 24$ h her | **STRIKTER RUHETAG (0 W)** | Immunologisches Open-Window; Herzmuskel-Schutz [Domain_02_Physiologie_Periodisierung.md §5.4]. |
| **R4.02** | **1** | Dissoziationsmuster C detektiert ($\text{HF}_{\max} \le \text{Normal} - 8$ bpm bei $\text{RPE} \ge 9$ und Watt-Einbruch) | **NOT-AUS: 48–72 h SPORT-RUHE** | Akuter NFOR-Verdacht (paradoxe Bradykardie) [Domain_02_Physiologie_Periodisierung.md §5.3]. |
| **R4.03** | **1** | Alkoholkonsum in den letzten 24 h $\lor$ Schlafdauer $< 6{,}0$ h $\lor$ Knieschmerzen | **KEINE INTENSITÄT / KEIN K3** (Max. 30m Z1 Spülen oder Ruhetag) | Zentralnervöse Dämpfung; Patellasehnen-Schutz [workflow-steuerung-und-routinen-v7.md]. |
| **R4.04** | **2** | Status = **Woche 4 (Deload)** | **MAXIMAL 1 DELOAD-REIZ / WOCHE** (Z2-Dominanz, Gesamt-TSS um $40\,\%$ gedrosselt) | Ermöglichung der zellulären Superkompensation [Domain_02_Physiologie_Periodisierung.md §3.4]. |
| **R4.05** | **3** | Key-Sessions in laufender Woche bereits $= 2$ | **SPERRE FÜR WEITERE SCHLÜSSELEINHEITEN** (Nur Z1 Rekom oder Z2 Endurance) | Harte Reizdichten-Schranke zum Schutz des *Vastus lateralis* [workflow-steuerung-und-routinen-v7.md]. |
| **R4.06** | **3** | Schlüsseleinheit vor $< 48$ Stunden absolviert | **KEINE SCHLÜSSELEINHEIT HEUTE** (Zwingend Ruhetag oder Z1 Spülen) | 48h ZNS- und Glykogen-Regenerationsfenster [workflow-steuerung-und-routinen-v7.md]. |
| **R4.07** | **3** | K3-Torque geplant, aber letzte Schwellen- oder K3-Einheit vor $< 72$ Stunden | **K3 VERSCHIEBEN** (Ersatz: 60m Z2-Aerobic-Flush) | 72h-Pufferregel für Drehmomenthärte [workflow-steuerung-und-routinen-v7.md]. |
| **R4.08** | **4** | **Readiness GRÜN:**<br>$\text{rMSSD}_{7\text{d}} \ge \text{Baseline} - 0{,}5 \times \text{SD} \;\land$<br>$\text{RHR} \le \text{Base} + 2 \text{ bpm} \;\land$<br>$\text{TSB} \ge -25$ | **FREIGABE DER GEPLANTEN SCHLÜSSELEINHEIT** (`THRESHOLD-TTE`, `K3-TORQUE` oder `VO2MAX`) | Vollständige kardiovaskuläre und vegetative Homöostase [Domain_02_Physiologie_Periodisierung.md §5.2]. |
| **R4.09** | **4** | **Readiness GELB:**<br>$\text{rMSSD}_{7\text{d}} \in [\text{Base} - 1{,}5 \times \text{SD}, \text{Base} - 0{,}5 \times \text{SD}] \;\lor$<br>$\text{RHR} \in [\text{Base} + 3, \text{Base} + 4] \;\lor$<br>$\text{TSB} \in [-35, -26]$ | **DOWNGRADE DER INTENSITÄT:**<br>- Schwelle $\rightarrow$ `SUSTAINED-SWEET-SPOT` (142 bpm Cap)<br>- K3 $\rightarrow$ `Z2-AEROBIC-FLUSH` (60 min @ 65 % FTP)<br>- Oder Key-Einheit um 24 h verschieben, heute Z1 Spülen | Vegetative Vorermüdung; Schutz vor Laktat-Überladung [Domain_01_Leistungsmetriken.md §2.9, Domain_02_Physiologie_Periodisierung.md §5.4]. |
| **R4.10** | **4** | **Readiness ROT:**<br>$\text{rMSSD}_{7\text{d}} < \text{Base} - 1{,}5 \times \text{SD} \;\lor$<br>$\text{RHR} \ge \text{Base} + 5 \text{ bpm} \;\lor$<br>$\text{TSB} < -35$ | **REGENERATIONSTAG:**<br>Wahlweise strikte Ruhe oder maximal 30m `Z1-ACTIVE-RECOVERY` (@ 48 % FTP @ 95 rpm) | Akute Erschöpfung des autonomen Nervensystems [Domain_01_Leistungsmetriken.md §2.9, Domain_02_Physiologie_Periodisierung.md §5.2]. |

---

## 5. Workout-Bibliothek

Alle Workouts sind strikt konform mit der Spezifikation in `intervals_icu_zwift_radsport_syntax_notebook_quelle.md` formatiert. Sie enthalten exakte Dauern, FTP-Prozente, Ziel-Kadenzen, ERG-/Freeride-Definitionen und Textprompts vor den Zeitangaben.

### 5.1 Z1: Aktive Regeneration (`Z1-ACTIVE-RECOVERY`)
- **Trainingsziel:** Durchblutung der Arbeitsmuskulatur, Aktivierung der Muskel-Venen-Pumpe, Beschleunigung des Laktatabbaus ohne kardiovaskulären Stress.
- **Gesamtdauer:** 30 Minuten (Strict) | **TSS:** ~11–13 | **IF:** 0,46–0,48 | **NP:** ~136–139 W (bei 290 W FTP)
- **Mindest-Erholungszeit:** 12–24 Stunden.
- **Intervals.icu / Zwift Syntax:**
```text
Warmup
- Lockeres Einrollen 5m ramp 40%-48% 90rpm

Main Set
- Vagus-Aktivierung und Spülen 20m 48% 95rpm

Cooldown
- Ausrollen 5m ramp 48%-40% 90rpm
```

---

### 5.2 Z2: Aerobe Grundlagenausdauer & Durability (`ENDURANCE-BASE`)
- **Trainingsziel:** Mitochondriale Biogenese, intramuskuläre Fettoxidation, Festigung der aeroben Basis ($Pw:HR < 3\,\%$) mit Sub-Threshold-Reizen.
- **Gesamtdauer:** 2:00 Stunden (Sonntags-Standard) | **TSS:** ~102 | **IF:** 0,71 | **NP:** ~207 W
- **Mindest-Erholungszeit:** 24–36 Stunden.
- **Intervals.icu / Zwift Syntax:**
```text
Warmup
- Progressives Einrollen 10m ramp 50%-68% 90rpm

Surge Block 3x
- Aerobe Basis Z2 25m 71% 90rpm
- Sub-Threshold Surge am Berg 5m 86% 85rpm

Cooldown
- Ruhiges Ausfahren 20m ramp 65%-45% 90rpm
```

---

### 5.3 Z2: Regeneratives Grundlagenspülen (`Z2-AEROBIC-FLUSH`)
- **Trainingsziel:** Schonende Kapillardurchblutung nach harten Schwellenblöcken ohne Erzeugung von Drehmoment- oder Laktatspitzen.
- **Gesamtdauer:** 60 Minuten | **TSS:** ~43 | **IF:** 0,65 | **NP:** ~188 W
- **Mindest-Erholungszeit:** 24 Stunden.
- **Intervals.icu / Zwift Syntax:**
```text
Warmup
- Einrollen 5m ramp 45%-60% 90rpm

Main Set
- Aerobic Flush ohne Spitzen 50m 65% 92rpm

Cooldown
- Auslaufen 5m ramp 55%-40% 90rpm
```

---

### 5.4 Sweet Spot: Monolithe (`SUSTAINED-SWEET-SPOT`)
- **Trainingsziel:** Maximierung der aeroben Enzymaktivität (MCT-1) bei hoher Time-in-Zone knapp unter der Schwelle mit minimaler ZNS-Ermüdung.
- **Gesamtdauer:** 60 Minuten | **TSS:** ~71 | **IF:** 0,84 | **NP:** ~244–248 W
- **Steuerungs-Cap:** **Strikter HR-Cap bei 142 bpm** in TrainerDay/Software!
- **Mindest-Erholungszeit:** 48 Stunden.
- **Intervals.icu / Zwift Syntax (Beispiel $2\times 20$m):**
```text
Warmup
- Einrollen 8m ramp 45%-70% 90rpm
- Opener Spin-up 2m 88% 100rpm
- Entlastung 2m 50% 85rpm

Main Set: Sweet Spot 2x
- Sweet Spot Monolith (HR-Cap 142 bpm!) 20m 92% 90rpm
- Aktive Pause 4m 55% 85rpm

Cooldown
- Ausfahren 4m ramp 55%-40% 85rpm
```

---

### 5.5 Schwellentraining: Time to Exhaustion (`THRESHOLD-TTE`)
- **Trainingsziel:** Ausbau der maximalen Haltezeit (TTE) exakt am maximalen Laktat-Steady-State (MLSS / VT2).
- **Gesamtdauer:** 60–75 Minuten | **TSS:** ~75–85 | **IF:** 0,88–0,92 | **NP:** ~255–267 W
- **Steuerungs-Cap:** **Strikter HR-Cap bei 144 bpm** (Puffer gegen unkontrolliertes Zone-5-Driften)!
- **Mindest-Erholungszeit:** 48–72 Stunden.
- **Intervals.icu / Zwift Syntax (Beispiel $3\times 12$m):**
```text
Warmup
- Progressives Einrollen 10m ramp 45%-75% 90rpm
- Schwellen-Opener 2m 95% 95rpm
- Kurze Pause 3m 50% 85rpm

Main Set: Threshold TTE 3x
- Schwellenblock am MLSS (HR-Cap 144 bpm!) 12m 98% 92rpm
- Aktive Erholung 4m 52% 85rpm

Cooldown
- Rekreation 5m ramp 55%-40% 85rpm
```

---

### 5.6 Laktat-Shuttling: Over-Unders (`OVER-UNDERS-SHUTTLE`)
- **Trainingsziel:** Gezielte Laktatflutung in der Over-Phase und erzwungene zelluläre Laktatoxidation in der fortdauernden Under-Phase (MCT-1/MCT-4 Enzyminduktion).
- **Gesamtdauer:** 60 Minuten | **TSS:** ~75 | **IF:** 0,86 | **NP:** ~250 W
- **Mindest-Erholungszeit:** 48–72 Stunden.
- **Intervals.icu / Zwift Syntax (Beispiel $3\times 12$m Blöcke):**
```text
Warmup
- Einrollen 8m ramp 45%-70% 90rpm
- Aktivierung 2m 90% 95rpm
- Pause 2m 50% 85rpm

Over-Under Serie 1 4x
- Under (Laktat verwerten) 2m 90% 90rpm
- Over (Laktat produzieren) 1m 106% 95rpm

Zwischenerholung
- Locker kurbeln 4m 50% 85rpm

Over-Under Serie 2 4x
- Under (Laktat verwerten) 2m 90% 90rpm
- Over (Laktat produzieren) 1m 106% 95rpm

Cooldown
- Ausrollen 6m ramp 55%-40% 85rpm
```

---

### 5.7 K3: Kontinuierliche Kraftausdauer (`K3-TORQUE-TTE`)
- **Trainingsziel:** Rekrutierung ermüdungsresistenter Typ-IIa-Muskelfasern gegen hohe Drehmomente ($\ge 40$ Nm) an der 165-mm-Kurbel.
- **Gesamtdauer:** 60 Minuten | **TSS:** ~66–70 | **IF:** 0,81–0,84 | **NP:** ~235–244 W
- **Steuerungs-Regel:** **KEIN HR-Cap!** Reine Watt- und Trittfrequenz-Steuerung ($65$ rpm).
- **Mindest-Erholungszeit:** **72 Stunden (peripher-muskulärer Limiter)!**
- **Intervals.icu / Zwift Syntax (Beispiel $4\times 6$m):**
```text
Warmup
- Einrollen 8m ramp 45%-65% 90rpm
- K3-Drehmoment-Priming 15s 100% 70rpm
- Vorbereitung 2m45s 55% 85rpm

Main Set: K3 Torque 4x
- K3 Bergdruck im Sitzen 6m 94% 65rpm
- Entlastung kurbeln 2m 55% 85rpm

Z2 Endurance Fill
- Gleichmäßiges Ausrollen Z2 12m 70% 90rpm

Cooldown
- Cooldown 5m ramp 50%-40% 85rpm
```

---

### 5.8 K3: Dynamische Drehmoment-Starts (`DYNAMIC-FORCE`)
- **Trainingsziel:** Explosive motorische Rekrutierung bei maximalem Drehmoment ($\sim 56$ Nm @ 388 W @ 65 rpm) mit sofortiger Überführung in Z2.
- **Gesamtdauer:** 60 Minuten | **TSS:** ~60 | **IF:** 0,77 | **NP:** ~225 W
- **Mindest-Erholungszeit:** 72 Stunden.
- **Intervals.icu / Zwift Syntax:**
```text
Warmup
- Einrollen 10m ramp 45%-68% 90rpm
- Drehmoment-Puls 15s 100% 70rpm
- Pause 2m 50% 85rpm

Dynamic Torque Serie 3x
- Drehmoment-Schlag 30s 134% 65rpm
- Aktive Pause 1m 50% 85rpm

Endurance Fill
- Grundlagenausdauer Z2 35m 68% 90rpm

Cooldown
- Ausrollen 6m ramp 55%-40% 85rpm
```

---

### 5.9 VO2max: Lange Intervalle (`VO2MAX-4X4`)
- **Trainingsziel:** Maximierung der Verweilzeit bei $> 90\,\% \text{VO}_2\text{max}$ zur Anhebung des kardialen Schlagvolumens.
- **Gesamtdauer:** 60 Minuten | **TSS:** ~72 | **IF:** 0,85 | **NP:** ~246 W
- **Mindest-Erholungszeit:** 48–72 Stunden.
- **Intervals.icu / Zwift Syntax:**
```text
Warmup
- Einrollen 10m ramp 45%-75% 90rpm
- Aktivierung 1m 95% 100rpm
- Pause 3m 50% 85rpm

Main Set: Helgerud 4x
- VO2max Intervall (Zielschnitt 112 %) 4m 112% 95rpm
- Aktive Erholung 3m 50% 85rpm

Cooldown
- Rekreation 11m ramp 55%-40% 85rpm
```

---

### 5.10 VO2max: Mikro-Intervalle nach Rønnestad (`VO2MAX-30-15`)
- **Trainingsziel:** Schnelle Entleerung und partielle Wiederauffüllung von $W'$ zur Maximierung der Zeit bei $> 90\,\% \text{VO}_2\text{max}$ bei reduzierter Laktatakkumulation.
- **Gesamtdauer:** 60 Minuten | **TSS:** ~78 | **IF:** 0,88 | **NP:** ~255 W
- **Mindest-Erholungszeit:** 48–72 Stunden.
- **Intervals.icu / Zwift Syntax (Beispiel 3 Serien à 10 Wdh.):**
```text
Warmup
- Progressives Einrollen 10m ramp 45%-75% 90rpm
- Opener Spin 1m 100% 105rpm
- Entlastung 3m 50% 85rpm

Serie 1 10x
- On 30s 125% 100rpm
- Off (Nicht rollen lassen!) 15s 50% 85rpm

Serienpause 1
- Aktive Erholung 3m 45% 80rpm

Serie 2 10x
- On 30s 125% 100rpm
- Off 15s 50% 85rpm

Serienpause 2
- Aktive Erholung 3m 45% 80rpm

Serie 3 10x
- On 30s 125% 100rpm
- Off 15s 50% 85rpm

Cooldown
- Geordnetes Ausfahren 6m ramp 55%-40% 85rpm
```

---

### 5.11 Neuromuskulär & Sprint (`ENDURANCE-SPRINTS`)
- **Trainingsziel:** Alaktazide Rekrutierung maximaler motorischer Einheiten, Schulung der intramuskulären Koordination ohne relevante aerobe Ermüdung.
- **Gesamtdauer:** 90–120 Minuten | **TSS:** ~85–105 | **IF:** 0,72 | **NP:** ~210 W
- **Mindest-Erholungszeit:** 24–48 Stunden.
- **Intervals.icu / Zwift Syntax:**
```text
Warmup
- Einrollen 15m ramp 50%-70% 90rpm

Z2 Block 1
- Grundlagenausdauer Z2 30m 70% 90rpm

Sprint 1
- All-Out Freeride Sprint im Stehen! 15s freeride 110rpm
- Volle Erholung 5m 50% 85rpm

Z2 Block 2
- Grundlagenausdauer Z2 30m 70% 90rpm

Sprint 2
- All-Out Freeride Sprint im Stehen! 15s freeride 110rpm
- Volle Erholung 5m 50% 85rpm

Cooldown
- Ruhiges Ausrollen 14m30s ramp 55%-40% 85rpm
```

---

## 6. Fehlende Schwellenwerte, Annahmen & Mathematische Standards

In den primären Datenquellen sind einzelne algorithmische Parameter implizit oder als Erfahrungswerte hinterlegt. Für die automatisierte Implementierung in einem Coding-Agenten gelten folgende explizite mathematische und physiologische Standardannahmen:

### 6.1 Mathematische Formeln & Algorithmen

#### 1. Normalized Power (NP) nach Coggan (Viertes-Potenz-Mittel)
Die Berechnung erfolgt über 1-Hz-Zeitreihen ohne Ausfilterung von Nullwerten (Rollphasen):
$$\bar{P}_{30}(i) = \frac{1}{30}\sum_{k=i-29}^{i} P(k), \qquad Q(i) = \bar{P}_{30}(i)^{4}$$
$$\mathrm{NP} = \left(\frac{1}{N-29}\sum_{i=30}^{N} Q(i)\right)^{1/4}$$
*Gültigkeit:* Mindestdauer $N \ge 1.200$ s ($20$ Minuten). Bei $N < 1.200$ s ist $\text{NP} = \text{AP}$ (arithmetisches Mittel) auszugeben [Domain_01_Leistungsmetriken.md §1.1.1, §1.1.5].

#### 2. Training Stress Score (TSS) & Intensity Factor (IF)
$$\mathrm{IF} = \frac{\mathrm{NP}}{\mathrm{FTP}}$$
$$\mathrm{TSS} = \frac{t_{s} \times \mathrm{NP} \times \mathrm{IF}}{\mathrm{FTP} \times 3.600} \times 100 = \frac{t_{s}}{3.600} \times \mathrm{IF}^{2} \times 100$$
wobei $t_s$ die Zeit in Sekunden darstellt [Domain_01_Leistungsmetriken.md §1.2, §1.3.1].

#### 3. Banister Impulse-Response (CTL, ATL, TSB)
Kontinuierliche exponentielle Glättung mit tagesdiskreter Auswertung:
$$\mathrm{CTL}_{n} = \mathrm{CTL}_{n-1} + (\mathrm{TSS}_{n} - \mathrm{CTL}_{n-1}) \times \left(1 - e^{-1/42}\right) \quad (\lambda_{\mathrm{CTL}} \approx 0{,}023529)$$
$$\mathrm{ATL}_{n} = \mathrm{ATL}_{n-1} + (\mathrm{TSS}_{n} - \mathrm{ATL}_{n-1}) \times \left(1 - e^{-1/7}\right) \quad (\lambda_{\mathrm{ATL}} \approx 0{,}133122)$$
$$\mathrm{TSB}_{n} = \mathrm{CTL}_{n-1} - \mathrm{ATL}_{n-1} \quad \text{(Vortagskonvention für Morgen-Entscheidungen)}$$
*Standardannahme:* Ruhetage gehen zwingend mit $\text{TSS} = 0{,}0$ in die Zeitreihe ein [Domain_01_Leistungsmetriken.md §2.2, §2.3, §2.4].

#### 4. Kurbellängen-spezifisches Drehmoment & Pedalkraft
Bei einer Kurbellänge $L = 165$ mm ($0{,}165$ m):
- Winkelgeschwindigkeit $\omega$:
  $$\omega = 2\pi \times \frac{\text{Kadenz (rpm)}}{60}$$
- Mittleres Drehmoment $M$ (Nm):
  $$M = \frac{P}{\omega} = \frac{P \times 60}{2\pi \times \text{Kadenz}}$$
- Mittlere effektive Pedalkraft $F$ (N):
  $$F = \frac{M}{L} = \frac{M}{0{,}165}$$
*Referenzwerte für die App:*
- K3 Peak ($275$ W @ $65$ rpm): $M = 40{,}4$ Nm | $F = 244{,}8$ N.
- K3 Dynamic ($388$ W @ $65$ rpm): $M = 57{,}0$ Nm | $F = 345{,}5$ N.
- Z2 Basis ($200$ W @ $91$ rpm): $M = 21{,}0$ Nm | $F = 127{,}1$ N [Domain_03_Pacing_Ernaehrung.md §0.1, workflow-steuerung-und-routinen-v7.md].

---

### 6.2 Standardannahmen für fehlende oder unvollständige API-Metriken

| Metrik / Parameter | Fehlender Wert / Fallback | Wissenschaftlich konsistenter Standardwert | Begründung & Referenz |
| :--- | :--- | :--- | :--- |
| **HRV-Baseline** | Wenn keine 30-Tage-Historie existiert | Gleitendes 14-Tage-Mittel; Fallback-SWC $= \pm 10\,\%$ vom Mittelwert | Standard-Sportkardiologie; Schützt vor Fehlinterpretationen bei Datenneueinstieg [Domain_02_Physiologie_Periodisierung.md §5.2]. |
| **HRV-Metrik** | Wenn nur SDNN statt rMSSD geliefert wird | $\text{rMSSD} \approx \text{SDNN} \times 0{,}75$ (Näherung) | rMSSD ist der primäre Marker des parasympathischen Vagustonus; SDNN reflektiert Gesamtvariabilität [Domain_02_Physiologie_Periodisierung.md §5.2]. |
| **Ramp Rate Baseline** | Vorwoche fehlt / Saisonstart | Setze $\text{RR}_{7\text{d}} = 0{,}0$ | Verhindert Überlastungs-Fehlalarme am ersten Tag [Domain_01_Leistungsmetriken.md §2.6]. |
| **LIT/MIT/HIT Schwellen** | VT1/VT2 nicht per Spiroergometrie gemessen | VT1 $\approx 75\,\%$ FTP ($89\,\%$ LTHR)<br>VT2 $\approx 100\,\%$ FTP ($100\,\%$ LTHR) | Etablierte Standardgrenzen für trainierte Amateure im Ausdauersport [Domain_02_Physiologie_Periodisierung.md §1.2]. |
| **eFTP / CP Konfidenz** | Keine Maximaltests in den letzten 42 Tagen | eFTP mit Unsicherheitsflag versehen; $\text{CP} \approx \text{FTP} / 0{,}95$ | CP liegt methodisch ca. 3–5 % über der Dauer-FTP [Domain_01_Leistungsmetriken.md §1.5.5]. |
| **$W'$ (Anaerobe Kapazität)**| Kein 3-Minuten-All-Out vorhanden | Standardwert $W' = 20{,}0$ kJ (Korridor $18–22$ kJ für 68 kg Athlet) | Physiologischer Standard für ausdauerbetonte Radsportler mit peripherem Limiter [Domain_01_Leistungsmetriken.md §1.5.4, Domain_03_Pacing_Ernaehrung.md §0.2]. |
| **$\tau_{W'}$ (Erholungskinetik)**| Intensitätsabhängige Zeitkonstante | $\tau_{W'} = 546 \times e^{-0{,}01 \times (\text{CP} - P_{\text{rec}})} + 316$ | Skiba et al. (2012) Erholungsformel [Domain_01_Leistungsmetriken.md §1.5.6]. |
| **Kompensatorische Pause**| Nach Einheiten mit RTL $> 2{,}5$ ($\text{TSS} / \text{CTL}$) | Folgetag zwingend $\text{TSS} \le 15$ (Z1 Rekom oder Ruhetag) | Relative Tageslast (RTL) übersteigt Gewohnheitslast signifikant [Domain_01_Leistungsmetriken.md §1.3.3]. |
| **Mensa-Ernährungsregel**| Automatischer Tagesschalter | Trainingstage: $+30$ g Carbs (Brötchen)<br>Ruhetage: Defizit $-300$ bis $-400$ kcal | Synchronisation mit "Fuel for the Work Required" [workflow-steuerung-und-routinen-v7.md §9]. |
