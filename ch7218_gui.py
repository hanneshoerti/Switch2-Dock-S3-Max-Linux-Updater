#!/usr/bin/env python3
"""Grafische Oberfläche für ch7218_update.py (Tkinter)."""
import argparse
import os
import queue
import subprocess
import sys
import tempfile
import threading
import traceback

import tkinter as tk
from tkinter import filedialog, messagebox, scrolledtext, ttk

import ch7218_update as core

HERE = os.path.dirname(os.path.abspath(__file__))
def _bundled_img():
    d = os.path.join(HERE, "firmware")
    if os.path.isdir(d):
        for n in sorted(os.listdir(d)):
            if n.upper().endswith(".IMG"):
                return os.path.join(d, n)
    return ""


BUNDLED_IMG = _bundled_img()   # nur bei privaten Builds mit FIRMWARE=... vorhanden
RULES_FILE = os.path.join(HERE, "70-ch7218.rules")
WORKDIR = os.path.join(os.path.expanduser("~"), "CH7218-Update")


class App:
    def __init__(self, root):
        self.root = root
        self.q = queue.Queue()
        self.busy = False
        root.title("CH7218 Firmware Update (Switch 2 Dock S3 Max)")
        root.geometry("820x560")
        root.minsize(640, 420)

        top = ttk.Frame(root, padding=10)
        top.pack(fill="x")
        ttk.Label(top, text="Firmware (IMG):").pack(side="left")
        self.img_var = tk.StringVar(value=BUNDLED_IMG)
        ttk.Entry(top, textvariable=self.img_var).pack(side="left", fill="x", expand=True, padx=6)
        self.b_browse = ttk.Button(top, text="Durchsuchen...", command=self.browse)
        self.b_browse.pack(side="left")

        btns = ttk.Frame(root, padding=(10, 0, 10, 6))
        btns.pack(fill="x")
        self.b_info = ttk.Button(btns, text="1. Gerät prüfen", command=self.do_info)
        self.b_backup = ttk.Button(btns, text="2. Sicherung", command=self.do_backup)
        self.b_flash = ttk.Button(btns, text="3. Firmware flashen", command=self.do_flash)
        self.b_restore = ttk.Button(btns, text="Sicherung zurückspielen", command=self.do_restore)
        self.b_udev = ttk.Button(btns, text="USB-Zugriff einrichten", command=self.do_udev)
        for b in (self.b_info, self.b_backup, self.b_flash, self.b_restore):
            b.pack(side="left", padx=(0, 6))
        self.b_udev.pack(side="right")
        self.buttons = (self.b_browse, self.b_info, self.b_backup, self.b_flash, self.b_restore, self.b_udev)

        pf = ttk.Frame(root, padding=(10, 0, 10, 6))
        pf.pack(fill="x")
        self.p_label = ttk.Label(pf, text="", width=18)
        self.p_label.pack(side="left")
        self.pbar = ttk.Progressbar(pf, maximum=100)
        self.pbar.pack(side="left", fill="x", expand=True)

        self.text = scrolledtext.ScrolledText(root, height=20, font=("monospace", 10), state="disabled")
        self.text.pack(fill="both", expand=True, padx=10, pady=(0, 10))

        core.log = lambda msg="": self.q.put(("log", str(msg)))
        core.PROGRESS = lambda label, done, total: self.q.put(("prog", label, done, total))

        self.write("Dock per USB-C anstecken, dann der Reihe nach 1 -> 2 -> 3.\n"
                   f"Sicherungen landen in {WORKDIR}\n"
                   "Falls 'keine Berechtigung' erscheint: 'USB-Zugriff einrichten' klicken und Dock neu anstecken.\n")
        if not BUNDLED_IMG:
            self.write("Firmware: über 'Durchsuchen...' die .IMG-Datei aus dem Update-Kit des Herstellers wählen\n"
                       "(z. B. S3_Max_Firmware_Upgrade_Kit/Windows/CH7218A-IMG.G607E.09.09.08.IMG).\n")
        root.after(50, self.poll)
        root.protocol("WM_DELETE_WINDOW", self.on_close)

    # ---------- helpers ----------
    def write(self, msg):
        self.text.configure(state="normal")
        self.text.insert("end", msg + ("\n" if not msg.endswith("\n") else ""))
        self.text.see("end")
        self.text.configure(state="disabled")

    def poll(self):
        try:
            while True:
                item = self.q.get_nowait()
                if item[0] == "log":
                    self.write(item[1])
                elif item[0] == "prog":
                    _, label, done, total = item
                    self.p_label.configure(text=label)
                    self.pbar["value"] = 100.0 * done / total if total else 100
                elif item[0] == "done":
                    self.set_busy(False)
                    if item[1]:
                        messagebox.showinfo("Fertig", item[1])
                elif item[0] == "error":
                    self.set_busy(False)
                    self.write("FEHLER: " + item[1])
                    messagebox.showerror("Fehler", item[1])
        except queue.Empty:
            pass
        self.root.after(50, self.poll)

    def set_busy(self, busy):
        self.busy = busy
        for b in self.buttons:
            b.configure(state="disabled" if busy else "normal")
        if not busy:
            self.p_label.configure(text="")

    def run(self, title, fn, done_msg=None):
        self.set_busy(True)
        self.pbar["value"] = 0
        self.write(f"\n=== {title} ===")

        def worker():
            try:
                fn()
                self.q.put(("done", done_msg))
            except core.ToolError as e:
                self.q.put(("error", str(e)))
            except Exception as e:
                self.q.put(("log", traceback.format_exc()))
                self.q.put(("error", f"{type(e).__name__}: {e}"))
        threading.Thread(target=worker, daemon=True).start()

    def ns(self, **kw):
        base = dict(vid=None, pid=None)
        base.update(kw)
        return argparse.Namespace(**base)

    # ---------- actions ----------
    def browse(self):
        p = filedialog.askopenfilename(title="Firmware wählen",
                                       filetypes=[("Firmware", "*.IMG *.img"), ("Alle Dateien", "*")])
        if p:
            self.img_var.set(p)

    def do_info(self):
        img = self.img_var.get().strip() or None
        self.run("Gerät prüfen", lambda: core.cmd_info(self.ns(img=img)))

    def do_backup(self):
        os.makedirs(WORKDIR, exist_ok=True)
        out = os.path.join(WORKDIR, f"ch7218-backup-{core.stamp()}.bin")
        self.run("Sicherung", lambda: core.cmd_backup(self.ns(output=out)))

    def do_flash(self):
        img = self.img_var.get().strip()
        if not img:
            messagebox.showerror("Fehler", "Keine Firmware-Datei gewählt.")
            return
        try:
            core.load_img(img)
        except core.ToolError as e:
            messagebox.showerror("Fehler", str(e))
            return
        if not messagebox.askyesno(
                "Firmware flashen?",
                f"{os.path.basename(img)}\n\nwird jetzt auf das Dock geschrieben.\n\n"
                "Während des Updates (ca. 1-2 Minuten):\n"
                " - Dock NICHT abstecken\n - Laptop nicht in den Standby schicken\n\n"
                "Fortfahren?", icon="warning"):
            return
        os.makedirs(WORKDIR, exist_ok=True)
        trace = os.path.join(WORKDIR, f"usb-trace-{core.stamp()}.txt")
        args = self.ns(img=img, yes=True, no_backup=False, outdir=WORKDIR, trace=trace)
        self.run("Firmware flashen", lambda: core.cmd_flash(args),
                 "Update abgeschlossen.\n\nDock jetzt ab- und wieder anstecken, "
                 "dann mit '1. Gerät prüfen' die neue Version kontrollieren.")

    def do_restore(self):
        os.makedirs(WORKDIR, exist_ok=True)
        path = filedialog.askopenfilename(title="Sicherung wählen", initialdir=WORKDIR,
                                          filetypes=[("Sicherungen", "ch7218-backup-*.bin *.bin"),
                                                     ("Alle Dateien", "*")])
        if not path:
            return
        try:
            data = core.load_backup(path)
        except core.ToolError as e:
            messagebox.showerror("Fehler", str(e))
            return
        ver = core.fw_version_in_image(data) or "unbekannt"
        ok, what = core.check_key_info(data)
        if not ok:
            messagebox.showerror("Fehler", f"Die Sicherung ist beschädigt (Prüfsumme {what}).")
            return
        if not messagebox.askyesno(
                "Sicherung zurückspielen?",
                f"{os.path.basename(path)}\nFirmware in der Sicherung: {ver}\n\n"
                "Vorher wird geprüft, ob die Sicherung von genau diesem Dock stammt. "
                "Falls nicht, wird abgebrochen, ohne etwas zu schreiben.\n\n"
                "Während des Vorgangs (ca. 1-2 Minuten):\n"
                " - Dock NICHT abstecken\n - Laptop nicht in den Standby schicken\n\n"
                "Fortfahren?", icon="warning"):
            return
        trace = os.path.join(WORKDIR, f"usb-trace-restore-{core.stamp()}.txt")
        args = self.ns(backup=path, yes=True, outdir=WORKDIR, trace=trace)
        self.run("Sicherung zurückspielen", lambda: core.cmd_restore(args),
                 f"Sicherung ({ver}) zurückgespielt.\n\nDock jetzt ab- und wieder anstecken, "
                 "dann mit '1. Gerät prüfen' die Version kontrollieren.")

    def do_udev(self):
        if not os.path.exists(RULES_FILE):
            messagebox.showerror("Fehler", "Regeldatei fehlt im Paket.")
            return
        tmp = tempfile.NamedTemporaryFile("w", suffix=".rules", delete=False)
        with open(RULES_FILE) as fh:
            tmp.write(fh.read())
        tmp.close()
        os.chmod(tmp.name, 0o644)
        cmd = ("install -m 644 '%s' /etc/udev/rules.d/70-ch7218.rules && "
               "udevadm control --reload-rules && udevadm trigger --subsystem-match=usb" % tmp.name)
        self.write("\n=== USB-Zugriff einrichten ===\nRoot-Passwort wird über pkexec abgefragt ...")

        def worker():
            try:
                r = subprocess.run(["pkexec", "sh", "-c", cmd], capture_output=True, text=True)
            except FileNotFoundError:
                self.q.put(("error", "pkexec nicht gefunden. Im Terminal ausführen:\n"
                                     f"sudo sh -c \"{cmd}\""))
                return
            finally:
                pass
            if r.returncode == 0:
                self.q.put(("log", "udev-Regel installiert."))
                self.q.put(("done", "USB-Zugriff eingerichtet.\nBitte das Dock jetzt ab- und wieder anstecken."))
            else:
                self.q.put(("error", f"Installation fehlgeschlagen ({r.returncode}).\n{r.stderr.strip()}"))
            try:
                os.unlink(tmp.name)
            except OSError:
                pass
        self.set_busy(True)
        threading.Thread(target=worker, daemon=True).start()

    def on_close(self):
        if self.busy and not messagebox.askyesno(
                "Wirklich beenden?",
                "Es läuft gerade ein Vorgang. Ein Abbruch während des Flashens kann das Dock unbrauchbar machen.\n\nTrotzdem beenden?",
                icon="warning"):
            return
        self.root.destroy()


def main():
    root = tk.Tk()
    try:
        ttk.Style().theme_use("clam")
    except tk.TclError:
        pass
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
