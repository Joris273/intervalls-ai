import customtkinter as ctk
import requests
from requests.auth import HTTPBasicAuth
import json
import os
import threading
from tkinter import filedialog, messagebox

# --- GUI Setup ---
ctk.set_appearance_mode("Dark")
ctk.set_default_color_theme("blue")

class API_Comprehensive_Debugger(ctk.CTk):
    def __init__(self):
        super().__init__()

        self.title("Intervals.icu API Lap/Interval Scanner")
        self.geometry("600x550")
        
        # API Key bitte zur Laufzeit eingeben (nicht im Code hinterlegen)
        self.api_key_var = ctk.StringVar(value="")
        # Beispiel-Aktivität mit bekannten Intervallen
        self.activity_id_var = ctk.StringVar(value="i117404767")
        self.path_var = ctk.StringVar(value=os.getcwd())
        
        self.create_widgets()

    def create_widgets(self):
        ctk.CTkLabel(self, text="API Scanner - Intervall-Hypothesen", font=("Roboto", 20, "bold")).pack(pady=15)

        config_frame = ctk.CTkFrame(self)
        config_frame.pack(pady=10, padx=20, fill="x")

        row1 = ctk.CTkFrame(config_frame, fg_color="transparent")
        row1.pack(fill="x", padx=10, pady=5)
        ctk.CTkLabel(row1, text="API Key:").pack(side="left")
        ctk.CTkEntry(row1, textvariable=self.api_key_var, width=300).pack(side="right")

        row2 = ctk.CTkFrame(config_frame, fg_color="transparent")
        row2.pack(fill="x", padx=10, pady=5)
        ctk.CTkLabel(row2, text="Activity ID:").pack(side="left")
        ctk.CTkEntry(row2, textvariable=self.activity_id_var, width=150).pack(side="right")

        row3 = ctk.CTkFrame(config_frame, fg_color="transparent")
        row3.pack(fill="x", padx=10, pady=5)
        ctk.CTkLabel(row3, text="Speicherort:").pack(side="left")
        ctk.CTkButton(row3, text="Ordner wählen...", command=self.choose_directory, width=120).pack(side="right")
        
        self.path_label = ctk.CTkLabel(config_frame, textvariable=self.path_var, text_color="gray", font=("Roboto", 10))
        self.path_label.pack(pady=(0, 10))

        self.btn_start = ctk.CTkButton(self, text="API Scanner starten", command=self.start_scan, fg_color="purple", hover_color="darkmagenta", height=40)
        self.btn_start.pack(pady=15, padx=20, fill="x")

        self.log_box = ctk.CTkTextbox(self, height=180, state="disabled")
        self.log_box.pack(pady=10, padx=20, fill="both", expand=True)
        self.log("Bereit. Scanner wird 4 verschiedene API-Endpunkte prüfen.")

    def log(self, message):
        self.log_box.configure(state="normal")
        self.log_box.insert("end", f"{message}\n")
        self.log_box.see("end")
        self.log_box.configure(state="disabled")

    def choose_directory(self):
        dir_ = filedialog.askdirectory()
        if dir_:
            self.path_var.set(dir_)
            self.log(f"Ordner ausgewählt: {dir_}")

    def start_scan(self):
        self.btn_start.configure(state="disabled", text="Scanne Endpunkte...")
        self.log("\n--- Starte Multi-Endpunkt Scan ---")
        threading.Thread(target=self.run_scan, daemon=True).start()

    def run_scan(self):
        api_key = self.api_key_var.get().strip()
        act_id = self.activity_id_var.get().strip()
        save_path = os.path.join(self.path_var.get(), f"comprehensive_laps_debug_{act_id}.json")

        base_url = "https://intervals.icu/api/v1/activity"
        
        # Das sind unsere 4 Hypothesen-Endpunkte
        endpoints = {
            "hypothesis_1_laps": f"{base_url}/{act_id}/laps",
            "hypothesis_2_intervals": f"{base_url}/{act_id}/intervals",
            "hypothesis_3_icu_intervals": f"{base_url}/{act_id}/icu_intervals",
            "hypothesis_4_main_with_params": f"{base_url}/{act_id}?includes=intervals,laps"
        }

        session = requests.Session()
        session.auth = HTTPBasicAuth('API_KEY', api_key)
        
        results_json = {}

        for hyp_name, url in endpoints.items():
            self.log(f"Teste: {hyp_name}...")
            try:
                response = session.get(url, timeout=15)
                
                # Wir versuchen die Antwort als JSON zu parsen, sonst speichern wir den puren Text
                try:
                    data = response.json()
                except Exception:
                    data = response.text
                
                results_json[hyp_name] = {
                    "url": url,
                    "status_code": response.status_code,
                    "response_type": str(type(data)),
                    "data": data
                }
                
                if response.status_code == 200:
                    self.log(f"  -> SUCCESS (200)!")
                else:
                    self.log(f"  -> FAIL ({response.status_code})")

            except Exception as e:
                self.log(f"  -> ERROR: {e}")
                results_json[hyp_name] = {"error": str(e)}

        try:
            with open(save_path, "w", encoding="utf-8") as f:
                json.dump(results_json, f, indent=4, ensure_ascii=False)
            
            self.log(f"\n✓ Scan beendet! Datei gespeichert unter:\n{save_path}")
            self.after(0, lambda: messagebox.showinfo("Erfolg", "Alle Hypothesen getestet. Bitte Datei hochladen!"))
        except Exception as e:
            self.log(f"❌ Fehler beim Speichern: {e}")
        
        finally:
            self.after(0, lambda: self.btn_start.configure(state="normal", text="API Scanner starten"))

if __name__ == "__main__":
    app = API_Comprehensive_Debugger()
    app.mainloop()