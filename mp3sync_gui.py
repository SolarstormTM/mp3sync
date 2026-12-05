#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Lars
#
# This program is free software: you can redistribute it and/or modify it under
# the terms of the GNU General Public License as published by the Free Software
# Foundation, either version 3 of the License, or (at your option) any later
# version. It is distributed WITHOUT ANY WARRANTY; without even the implied
# warranty of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.
# See the file LICENSE or <https://www.gnu.org/licenses/>.
"""Grafische Oberfläche für mp3sync (mp3sync.py muss im selben Ordner liegen)."""
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
import tkinter as tk
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import mp3sync


# bg, Textfelder, Text, Knöpfe, deaktiviert, Auswahl, Rahmen
PALETTES = {
    False: ("#e8e8e8", "#ffffff", "#1a1a1a", "#dcdcdc", "#8a8a8a", "#3d6fa5", "#a0a0a0"),
    True: ("#2b2b2b", "#1e1e1e", "#e6e6e6", "#3c3c3c", "#7d7d7d", "#3d6fa5", "#555555"),
}


def output(*cmd):
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=1)
        return res.stdout.strip().lower() if res.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return ""


def system_is_dark():
    """Dunkles Design laut Betriebssystem? Ohne Auskunft: hell."""
    if sys.platform == "win32":
        try:
            import winreg
            with winreg.OpenKey(
                    winreg.HKEY_CURRENT_USER,
                    r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as k:
                return winreg.QueryValueEx(k, "AppsUseLightTheme")[0] == 0
        except OSError:
            return False
    if sys.platform == "darwin":
        return output("defaults", "read", "-g", "AppleInterfaceStyle") == "dark"
    forced = os.environ.get("GTK_THEME", "").lower()
    if forced:  # ausdrücklich gesetztes GTK-Design hat Vorrang
        return "dark" in forced
    # Freedesktop-Portal (GNOME, KDE u. a.): 1 = dunkel, 2 = hell, 0 = egal
    portal = output("gdbus", "call", "--session",
                    "--dest", "org.freedesktop.portal.Desktop",
                    "--object-path", "/org/freedesktop/portal/desktop",
                    "--method", "org.freedesktop.portal.Settings.Read",
                    "org.freedesktop.appearance", "color-scheme")
    if "uint32 1" in portal:
        return True
    if "uint32 2" in portal:
        return False
    scheme = output("gsettings", "get", "org.gnome.desktop.interface", "color-scheme")
    if "prefer-" in scheme:
        return "dark" in scheme
    for cmd in (("gsettings", "get", "org.gnome.desktop.interface", "gtk-theme"),
                ("gsettings", "get", "org.cinnamon.desktop.interface", "gtk-theme"),
                ("xfconf-query", "-c", "xsettings", "-p", "/Net/ThemeName"),
                ("kreadconfig6", "--group", "General", "--key", "ColorScheme"),
                ("kreadconfig5", "--group", "General", "--key", "ColorScheme")):
        name = output(*cmd)
        if name:
            return "dark" in name
    return False


def apply_theme(root, listbox, dark):
    bg, field, fg, button, off, select, border = PALETTES[dark]
    st = ttk.Style(root)
    st.theme_use("clam")  # lässt sich vollständig einfärben
    st.configure(".", background=bg, foreground=fg, fieldbackground=field,
                 troughcolor=field, bordercolor=border, lightcolor=bg,
                 darkcolor=bg, insertcolor=fg, arrowcolor=fg,
                 selectbackground=select, selectforeground="#ffffff")
    st.map(".", foreground=[("disabled", off)], background=[("active", button)])
    for name in ("TButton", "TCombobox", "TSpinbox", "TScrollbar"):
        st.configure(name, background=button)
    st.map("TButton", background=[("disabled", bg), ("active", border)])
    for name in ("TEntry", "TCombobox", "TSpinbox"):
        st.map(name, fieldbackground=[("disabled", bg), ("readonly", field)],
               foreground=[("disabled", off), ("readonly", fg)])
    st.configure("TCheckbutton", indicatorbackground=field, indicatorforeground=fg)
    st.map("TCheckbutton", indicatorbackground=[("disabled", bg)])
    st.configure("TProgressbar", background=select)
    root.configure(background=bg)
    listbox.configure(background=field, foreground=fg, selectbackground=select,
                      selectforeground="#ffffff", highlightbackground=border,
                      highlightcolor=select)
    # Aufklappliste der Combobox ist ein klassisches Tk-Widget
    for key, value in (("background", field), ("foreground", fg),
                       ("selectBackground", select), ("selectForeground", "#ffffff")):
        root.option_add(f"*TCombobox*Listbox.{key}", value)
    try:
        popdown = root.tk.eval(f"ttk::combobox::PopdownWindow {listbox.quality_box}")
        root.tk.call(f"{popdown}.f.l", "configure", "-background", field,
                     "-foreground", fg)
    except (AttributeError, tk.TclError):
        pass


class App:
    def __init__(self, root):
        self.root = root
        root.title("MP3-Sync")
        root.geometry("750x600")
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.cfg = mp3sync.load_settings()
        self.src = tk.StringVar(value=self.cfg["src"])
        self.dst = tk.StringVar(value=self.cfg["dst"])
        self.jobs, self.compared = [], None
        self.events = queue.Queue()
        self.stop = threading.Event()
        self.worker = None
        self.closing = False

        f = ttk.Frame(root, padding=10)
        f.pack(fill="both", expand=True)
        f.columnconfigure(1, weight=1)
        f.rowconfigure(5, weight=1)
        self.inputs = []
        for row, (text, var) in enumerate(
                [("Quelle (hohe Qualität)", self.src), ("Ziel (MP3)", self.dst)]):
            ttk.Label(f, text=text).grid(row=row, column=0, sticky="w")
            e = ttk.Entry(f, textvariable=var)
            e.grid(row=row, column=1, sticky="ew", padx=5, pady=2)
            b = ttk.Button(f, text="Wählen ...", command=lambda v=var: self.pick(v))
            b.grid(row=row, column=2)
            self.inputs += [e, b]
            var.trace_add("write", lambda *_: self.invalidate())

        ttk.Label(f, text="Qualität").grid(row=2, column=0, sticky="w")
        self.quality = ttk.Combobox(f, state="readonly",
                                    values=[n for n, _ in mp3sync.QUALITIES])
        self.quality.current(self.cfg["quality"])
        self.quality.grid(row=2, column=1, sticky="w", padx=5, pady=2)

        opts = ttk.LabelFrame(f, text="Einstellungen", padding=5)
        opts.grid(row=3, column=0, columnspan=3, sticky="ew", pady=5)
        self.workers = tk.StringVar(value=str(self.cfg["workers"]))
        ttk.Label(opts, text="Parallele Konvertierungen").grid(row=0, column=0, sticky="w")
        spin = ttk.Spinbox(opts, from_=1, to=64, width=5, textvariable=self.workers)
        spin.grid(row=0, column=1, sticky="w", padx=5)
        self.inputs.append(spin)
        self.toggles = {}
        for n, (key, label) in enumerate(mp3sync.TOGGLES, 1):
            var = self.toggles[key] = tk.BooleanVar(value=self.cfg[key])
            c = ttk.Checkbutton(opts, text=label, variable=var, command=self.invalidate)
            c.grid(row=n, column=0, columnspan=2, sticky="w")
            self.inputs.append(c)

        bar = ttk.Frame(f)
        bar.grid(row=4, column=0, columnspan=3, sticky="w", pady=5)
        self.b_compare = ttk.Button(bar, text="Vergleichen", command=self.compare)
        self.b_start = ttk.Button(bar, text="Starten", command=self.start, state="disabled")
        self.b_stop = ttk.Button(bar, text="Abbrechen", command=self.stop.set, state="disabled")
        for b in (self.b_compare, self.b_start, self.b_stop):
            b.pack(side="left", padx=(0, 5))

        self.list = tk.Listbox(f)
        self.list.grid(row=5, column=0, columnspan=3, sticky="nsew")
        scroll = ttk.Scrollbar(f, command=self.list.yview)
        scroll.grid(row=5, column=3, sticky="ns")
        self.list.config(yscrollcommand=scroll.set)
        self.progress = ttk.Progressbar(f)
        self.progress.grid(row=6, column=0, columnspan=3, sticky="ew", pady=5)
        self.status = ttk.Label(f, text="Ordner wählen und vergleichen.")
        self.status.grid(row=7, column=0, columnspan=3, sticky="w")
        self.list.quality_box = str(self.quality)
        self.dark = None
        self.checked = 0.0
        self.update_theme()
        root.bind("<FocusIn>", lambda _: self.update_theme(), add="+")
        self.poll()

    def update_theme(self):
        """Beim Start und beim Zurückwechseln ins Fenster das Systemdesign prüfen."""
        if self.checked and time.monotonic() - self.checked < 3:
            return
        self.checked = time.monotonic()
        dark = system_is_dark()
        if dark != self.dark:
            self.dark = dark
            apply_theme(self.root, self.list, dark)

    def settings(self):
        """Aktuelle Eingaben übernehmen und speichern."""
        try:
            self.cfg["workers"] = max(1, min(int(self.workers.get()), 64))
        except ValueError:
            pass
        self.workers.set(str(self.cfg["workers"]))
        self.cfg.update({k: v.get() for k, v in self.toggles.items()})
        self.cfg.update(src=self.src.get(), dst=self.dst.get(),
                        quality=self.quality.current())
        mp3sync.save_settings(self.cfg)
        return dict(self.cfg)

    def pick(self, var):
        d = filedialog.askdirectory(initialdir=var.get() or str(Path.home()), mustexist=False)
        if d:
            var.set(d)

    def invalidate(self):
        self.jobs = []
        self.b_start.config(state="disabled")

    def busy(self, on):
        for w in self.inputs + [self.b_compare]:
            w.config(state="disabled" if on else "normal")
        self.quality.config(state="disabled" if on else "readonly")
        if on:
            self.b_start.config(state="disabled")
        else:
            self.b_stop.config(state="disabled")

    def run(self, func, *args):
        self.busy(True)
        self.worker = threading.Thread(target=func, args=args)
        self.worker.start()

    def compare(self):
        a, b = self.src.get(), self.dst.get()
        if not a or not b or not Path(a).is_dir():
            messagebox.showerror("MP3-Sync", "Bitte Quelle und Ziel wählen.")
            return
        src, dst = Path(a).resolve(), Path(b).resolve()
        if src == dst or src in dst.parents or dst in src.parents:
            messagebox.showerror("MP3-Sync", "Quelle und Ziel dürfen nicht ineinander liegen.")
            return
        self.invalidate()
        self.target = dst
        self.list.delete(0, "end")
        self.status.config(text="Vergleiche ...")
        self.run(self.compare_worker, src, dst, self.settings())

    def compare_worker(self, src, dst, cfg):
        try:
            dst.mkdir(parents=True, exist_ok=True)
            self.events.put(("compared", src, *mp3sync.plan(src, dst, cfg)))
        except OSError as e:
            self.events.put(("error", str(e)))

    def start(self):
        self.stop.clear()
        self.progress.config(maximum=len(self.jobs), value=0)
        self.run(self.convert_worker, list(self.jobs), self.settings(), self.target)
        self.b_stop.config(state="normal")

    def convert_worker(self, jobs, cfg, dst):
        qargs = mp3sync.QUALITIES[cfg["quality"]][1]

        def one(i, s, t, over):
            if self.stop.is_set():
                return i, False, None
            return i, True, mp3sync.convert(s, t, qargs, over, cfg["loudness"])

        errors, done = [], 0
        with ThreadPoolExecutor(max_workers=cfg["workers"]) as pool:
            futures = [pool.submit(one, i, *job) for i, job in enumerate(jobs)]
            for fut in as_completed(futures):
                i, ran, err = fut.result()
                if ran:
                    done += 1
                    if err:
                        errors.append(f"{jobs[i][0]}: {err}")
                    self.events.put(("file", i, err, done))
        logged = bool(errors) and mp3sync.write_log(errors)
        note = mp3sync.playlist_status(dst) if cfg["playlist"] else ""
        self.events.put(("finished", done - len(errors), len(errors),
                         len(jobs) - done, logged, note))

    def poll(self):
        while not self.events.empty():
            kind, *data = self.events.get()
            if kind == "compared":
                src, self.jobs, orphans = data
                self.compared = src
                for s, _, over in self.jobs:
                    self.list.insert("end", ("ERSETZEN: " if over else "NEU: ")
                                     + mp3sync.printable(s.relative_to(src)))
                for o in orphans:
                    self.list.insert("end", f"VERWAIST (nur Info): {mp3sync.printable(o)}")
                self.busy(False)
                self.b_start.config(state="normal" if self.jobs or self.toggles["playlist"].get()
                                    else "disabled")
                self.status.config(text=f"{len(self.jobs)} zu bearbeiten, {len(orphans)} verwaist.")
            elif kind == "file":
                i, err, done = data
                name = mp3sync.printable(self.jobs[i][0].relative_to(self.compared))
                self.list.delete(i)
                self.list.insert(i, f"FEHLER: {name} ({err})" if err else f"ok: {name}")
                self.progress.config(value=done)
            elif kind == "finished":
                ok, errors, skipped, logged, note = data
                self.busy(False)
                self.jobs = []
                log = f" Protokoll: {mp3sync.LOGFILE}" if logged else ""
                self.status.config(
                    text=f"{ok} erledigt, {errors} Fehler, {skipped} nicht bearbeitet. {note}{log}")
            elif kind == "error":
                self.busy(False)
                self.status.config(text=f"Fehler: {data[0]}")
        if self.closing and not (self.worker and self.worker.is_alive()):
            self.root.destroy()
            return
        self.root.after(100, self.poll)

    def close(self):
        """Laufende Konvertierungen sauber beenden, dann schließen."""
        self.settings()
        self.closing = True
        self.stop.set()
        self.status.config(text="Wird beendet ...")


def main():
    root = tk.Tk()
    if not shutil.which("ffmpeg"):
        root.withdraw()
        messagebox.showerror("MP3-Sync", "ffmpeg fehlt (sudo apt install ffmpeg).")
        return
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
