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
"""mp3sync: fehlende MP3-Kopien aus einem HQ-Ordner erzeugen (ncurses + ffmpeg)."""
import curses
import json
import locale
import os
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

# Reihenfolge = Priorität, falls ein Titel in mehreren Formaten vorliegt
AUDIO_EXT = [".flac", ".wav", ".aiff", ".aif", ".alac", ".ape", ".wv", ".dsf",
             ".dff", ".m4a", ".ogg", ".opus", ".aac", ".wma", ".mp3"]

QUALITIES = [
    ("128 kbit/s CBR", ["-b:a", "128k"]),
    ("192 kbit/s CBR", ["-b:a", "192k"]),
    ("256 kbit/s CBR", ["-b:a", "256k"]),
    ("320 kbit/s CBR", ["-b:a", "320k"]),
    ("VBR V2 (ca. 190 kbit/s)", ["-q:a", "2"]),
    ("VBR V0 (ca. 245 kbit/s)", ["-q:a", "0"]),
]
DEFAULT_QUALITY = 1

CONFIG = Path.home() / ".config" / "mp3sync.json"
LOGFILE = Path.home() / "mp3sync-fehler.log"
PLAYLIST = "mp3sync.m3u"
COVER_NAMES = ("cover", "folder", "front", "albumart")
COVER_EXT = (".jpg", ".jpeg", ".png")
TOGGLES = [
    ("covers", "Cover-Dateien mitkopieren (cover/folder/front/albumart)"),
    ("newer", "Neu konvertieren, wenn Quelle neuer (ÜBERSCHREIBT)"),
    ("safe_names", "Namen für FAT32/exFAT anpassen"),
    ("loudness", "Lautstärke angleichen"),
    ("playlist", f"Playlist {PLAYLIST} im Ziel erzeugen/aktualisieren"),
]
DEFAULTS = {"src": "", "dst": "", "quality": DEFAULT_QUALITY,
            "workers": os.cpu_count() or 2, "covers": True,
            "newer": False, "safe_names": False, "loudness": False,
            "playlist": False}


def load_settings():
    cfg = dict(DEFAULTS)
    try:
        data = json.loads(CONFIG.read_text(encoding="utf-8"))
        cfg.update({k: v for k, v in data.items()
                    if k in DEFAULTS and type(v) is type(DEFAULTS[k])})
    except (OSError, ValueError, AttributeError):
        pass
    cfg["quality"] = max(0, min(cfg["quality"], len(QUALITIES) - 1))
    cfg["workers"] = max(1, min(cfg["workers"], 64))
    return cfg


def save_settings(cfg):
    try:
        CONFIG.parent.mkdir(parents=True, exist_ok=True)
        CONFIG.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    except (OSError, UnicodeError):
        pass  # Merken ist nur Komfort


def write_log(errors):
    """Fehler anhängen; liefert False, wenn das Protokoll nicht schreibbar ist."""
    try:
        with open(LOGFILE, "a", encoding="utf-8", errors="replace") as f:
            f.write(f"--- {time.strftime('%d.%m.%Y %H:%M:%S')} ---\n")
            f.write("\n".join(errors) + "\n")
        return True
    except OSError:
        return False


# ---------- Oberfläche ----------

def put(win, y, text, attr=0):
    h, w = win.getmaxyx()
    if 0 <= y < h and w > 1:
        safe = text.encode("utf-8", "replace").decode("utf-8")
        safe = "".join(c if c.isprintable() else "?" for c in safe)
        try:
            win.addnstr(y, 0, safe, w - 1, attr)
        except curses.error:
            pass


def menu(win, title, items, hint, pos=0, extra_keys=()):
    """Scrollbare Liste. Liefert (taste, index); taste ist 'enter', 'q' o. ä."""
    top = 0
    while True:
        win.erase()
        h = win.getmaxyx()[0]
        rows = max(1, h - 4)
        pos = max(0, min(pos, len(items) - 1))
        top = min(top, pos)
        if pos >= top + rows:
            top = pos - rows + 1
        put(win, 0, title, curses.A_BOLD)
        for i, item in enumerate(items[top:top + rows]):
            put(win, 2 + i, "  " + item,
                curses.A_REVERSE if top + i == pos else 0)
        put(win, h - 1, hint, curses.A_DIM)
        win.refresh()
        key = win.getch()
        if key in (curses.KEY_UP, ord("k")):
            pos -= 1
        elif key in (curses.KEY_DOWN, ord("j")):
            pos += 1
        elif key == curses.KEY_PPAGE:
            pos -= rows
        elif key == curses.KEY_NPAGE:
            pos += rows
        elif key in (10, 13, curses.KEY_ENTER, curses.KEY_RIGHT):
            return "enter", pos
        elif key in (curses.KEY_LEFT, curses.KEY_BACKSPACE, 127, 8):
            return "back", pos
        elif key == ord("q"):
            return "q", pos
        elif 0 <= key < 256 and chr(key) in extra_keys:
            return chr(key), pos


def choose_dir(win, title, start):
    cur = Path(start).resolve()
    show_hidden = False
    pos = 0
    while True:
        try:
            subs = sorted((p.name for p in cur.iterdir() if p.is_dir()
                           and (show_hidden or not p.name.startswith("."))),
                          key=str.casefold)
        except OSError:
            subs = []
        items = ["[ DIESEN ORDNER WÄHLEN ]", "../"] + [s + "/" for s in subs]
        key, pos = menu(
            win, f"{title}: {cur}", items,
            "Enter/→ öffnen  ← zurück  s wählen  n neuer Ordner  . versteckte  q Ende",
            pos, extra_keys="sn.")
        if key == "q":
            return None
        if key == "s" or (key == "enter" and pos == 0):
            return cur
        if key == "back" or (key == "enter" and pos == 1):
            cur, pos = cur.parent, 0
        elif key == "enter":
            cur, pos = cur / subs[pos - 2], 0
        elif key == ".":
            show_hidden = not show_hidden
        elif key == "n":
            win.erase()
            put(win, 0, f"Neuer Ordner in {cur} (leer = Abbruch):")
            curses.echo()
            name = os.fsdecode(win.getstr(1, 0, 200)).strip()
            curses.noecho()
            if name:
                try:
                    (cur / name).mkdir(exist_ok=True)
                    cur, pos = cur / name, 0
                except OSError as e:
                    put(win, 3, f"Fehler: {e} (Taste drücken)")
                    win.getch()


# ---------- Vergleich und Konvertierung ----------

def scan(root):
    """Alle Audiodateien als relative Pfade."""
    def fail(err):
        raise err  # unlesbare Ordner nicht stillschweigend überspringen

    for base, dirs, files in os.walk(root, onerror=fail):
        dirs.sort()
        for name in sorted(files):
            if name.startswith("."):
                continue  # versteckte und temporäre Dateien
            if Path(name).suffix.lower() in AUDIO_EXT:
                yield (Path(base) / name).relative_to(root)


def key_of(rel):
    return rel.with_suffix("").as_posix().casefold()


def safe_rel(rel):
    """Zeichen ersetzen, die FAT32/exFAT nicht erlaubt."""
    parts = []
    for part in rel.parts:
        part = "".join("_" if c in '<>:"\\|?*' or ord(c) < 32 else c for c in part)
        parts.append(part.rstrip(" .") or "_")
    return Path(*parts)


def plan(src, dst, cfg):
    """Liefert (jobs, verwaiste MP3s). Ein Job ist (Quelle, Ziel, überschreiben)."""
    have = {}
    if dst.exists():
        for r in scan(dst):
            if r.suffix.lower() == ".mp3":
                have[key_of(r)] = r

    best = {}  # je Titel die beste Quelldatei
    for rel in scan(src):
        k = key_of(rel)
        rank = AUDIO_EXT.index(rel.suffix.lower())
        if k not in best or rank < best[k][0]:
            best[k] = (rank, rel)

    jobs, used, covers = [], set(), {}
    for k in sorted(best):
        rel = best[k][1]
        out = rel.with_suffix("")
        if cfg["safe_names"]:
            out = safe_rel(out)
        name, n = out.name, 2
        while out.as_posix().casefold() in used:  # gleiche Namen nach Anpassung
            out = out.with_name(f"{name} ({n})")
            n += 1
        t = out.as_posix().casefold()
        used.add(t)
        covers[rel.parent] = out.parent
        source = src / rel
        old = have.get(t)
        target = dst / (old if old else out.parent / (out.name + ".mp3"))
        if old is None or target.stat().st_size == 0:
            jobs.append((source, target, False))
        elif cfg["newer"] and source.stat().st_mtime > target.stat().st_mtime + 2:
            jobs.append((source, target, True))  # 2 s Toleranz wegen FAT

    if cfg["covers"]:
        seen = set()
        for folder, out in sorted(covers.items()):
            for f in sorted((src / folder).iterdir()):
                if (f.is_file() and f.suffix.lower() in COVER_EXT
                        and f.stem.lower().startswith(COVER_NAMES)):
                    target = dst / out / (safe_rel(Path(f.name)) if cfg["safe_names"]
                                          else f.name)
                    t = str(target).casefold()
                    if not target.exists() and t not in seen:
                        seen.add(t)
                        jobs.append((f, target, False))

    orphans = [have[k] for k in sorted(have) if k not in used]
    return jobs, orphans


def write_playlist(dst):
    """Alle MP3s im Ziel mit relativen Pfaden auflisten. Liefert die Anzahl."""
    tracks = sorted((r.as_posix() for r in scan(dst)
                     if r.suffix.lower() == ".mp3" and (dst / r).stat().st_size > 0),
                    key=lambda t: [p.casefold() for p in t.split("/")])
    # "./" verhindert, dass Namen mit "#" als Kommentar gelten
    lines = ["#EXTM3U"] + [("./" + t) if t.startswith("#") else t for t in tracks]
    tmp = dst / ".mp3sync-playlist.part"
    tmp.write_text("\n".join(lines) + "\n", encoding="utf-8",
                   errors="surrogateescape")
    os.replace(tmp, dst / PLAYLIST)
    return len(tracks)


def playlist_status(dst):
    try:
        return f"Playlist {PLAYLIST}: {write_playlist(dst)} Titel."
    except (OSError, UnicodeError) as e:
        return f"Playlist-Fehler: {printable(e)}"


def run_ffmpeg(source, target, qargs, cover, loudness):
    # Ogg/Opus speichern die Tags am Audiostream statt an der Datei
    meta = "0:s:a:0" if source.suffix.lower() in (".ogg", ".opus") else "0"
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(source),
           "-map", "0:a:0"]
    if cover:
        cmd += ["-map", "0:v?", "-c:v", "copy", "-disposition:v", "attached_pic"]
    cmd += ["-map_metadata", meta, "-c:a", "libmp3lame", *qargs]
    if loudness:  # EBU R128; loudnorm rechnet intern mit 192 kHz
        cmd += ["-af", "loudnorm=I=-16:TP=-1.5:LRA=11"]
    if loudness or source.suffix.lower() in (".dsf", ".dff"):
        cmd += ["-ar", "44100"]
    cmd += ["-id3v2_version", "3", "-f", "mp3", str(target)]
    return subprocess.run(cmd, capture_output=True, text=True, errors="replace")


def convert(source, target, qargs, overwrite=False, loudness=False):
    """Erst in eine temporäre Datei schreiben, damit keine halben MP3s bleiben."""
    tmp = None
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        if not overwrite and target.exists() and target.stat().st_size > 0:
            return None  # ohne Auftrag nichts überschreiben
        fd, name = tempfile.mkstemp(prefix=".mp3sync-", suffix=".part",
                                    dir=target.parent)
        os.close(fd)
        tmp = Path(name)
        ext = source.suffix.lower()
        if ext in COVER_EXT or (ext == ".mp3" and not loudness):
            shutil.copyfile(source, tmp)  # MP3 nicht erneut komprimieren
        else:
            res = run_ffmpeg(source, tmp, qargs, True, loudness)
            if res.returncode != 0:  # z. B. nicht übernehmbares Cover
                res = run_ffmpeg(source, tmp, qargs, False, loudness)
            if res.returncode != 0:
                lines = res.stderr.strip().splitlines()
                return lines[-1] if lines else "ffmpeg-Fehler"
        mask = os.umask(0)
        os.umask(mask)
        try:
            os.chmod(tmp, 0o666 & ~mask)
        except OSError:
            pass  # z. B. Netzlaufwerke ohne Unix-Rechte
        os.replace(tmp, target)
        return None
    except OSError as e:
        return str(e)
    finally:
        if tmp is not None and tmp.exists():
            tmp.unlink()


def printable(path):
    return str(path).encode("utf-8", "replace").decode("utf-8")


def options_menu(win, cfg):
    pos = 0
    while True:
        items = ["[ WEITER: Ordner vergleichen ]",
                 f"Qualität: {QUALITIES[cfg['quality']][0]}",
                 f"Parallele Konvertierungen: {cfg['workers']}  (+/-)"]
        items += [f"[{'x' if cfg[k] else ' '}] {label}" for k, label in TOGGLES]
        key, pos = menu(win, "3) Einstellungen", items,
                        "Enter ändern  +/- Anzahl  q Ende", pos, extra_keys="+-")
        if key == "q":
            return False
        if key == "+" and pos == 2:
            cfg["workers"] = min(64, cfg["workers"] + 1)
        elif key == "-" and pos == 2:
            cfg["workers"] = max(1, cfg["workers"] - 1)
        elif key == "enter" and pos == 0:
            return True
        elif key == "enter" and pos == 1:
            k, q = menu(win, "MP3-Qualität", [n for n, _ in QUALITIES],
                        "Enter wählen  q zurück", cfg["quality"])
            if k == "enter":
                cfg["quality"] = q
        elif key == "enter" and pos >= 3:
            name = TOGGLES[pos - 3][0]
            cfg[name] = not cfg[name]


def ui(win, cfg):
    try:
        curses.use_default_colors()  # Farben des Terminals (hell/dunkel) nutzen
    except curses.error:
        pass
    try:
        curses.curs_set(0)
    except curses.error:
        pass

    def start_at(saved, fallback):
        return saved if saved and Path(saved).is_dir() else fallback

    src = choose_dir(win, "1) Quelle (hohe Qualität)",
                     start_at(cfg["src"], Path.cwd()))
    if src is None:
        return None
    while True:
        dst = choose_dir(win, "2) Ziel (MP3-Kopie)", start_at(cfg["dst"], src.parent))
        if dst is None:
            return None
        if dst != src and src not in dst.parents and dst not in src.parents:
            break
        put(win, win.getmaxyx()[0] - 2,
            "Quelle und Ziel dürfen nicht ineinander liegen! (Taste drücken)",
            curses.A_BOLD)
        win.getch()

    if not options_menu(win, cfg):
        return None
    cfg["src"], cfg["dst"] = str(src), str(dst)
    save_settings(cfg)

    win.erase()
    put(win, 0, "Vergleiche Ordner ...")
    win.refresh()
    jobs, orphans = plan(src, dst, cfg)
    if not jobs and not orphans:
        return src, dst, [], orphans

    items = [("ERSETZEN " if over else "NEU      ") + str(s.relative_to(src))
             for s, _, over in jobs]
    items += ["VERWAIST " + str(o) + "  (nur Info)" for o in orphans]
    while True:
        key, _ = menu(win, f"{len(jobs)} zu bearbeiten, {len(orphans)} verwaist",
                      items, "↑/↓ blättern  s STARTEN/weiter  q Abbruch",
                      extra_keys="s")
        if key == "s":
            return src, dst, jobs, orphans
        if key == "q":
            return None


def main():
    locale.setlocale(locale.LC_ALL, "")
    if not shutil.which("ffmpeg"):
        sys.exit("ffmpeg fehlt. Installation: sudo apt install ffmpeg")
    try:
        cfg = load_settings()
        result = curses.wrapper(ui, cfg)
    except KeyboardInterrupt:
        sys.exit("Abgebrochen.")
    except OSError as e:
        sys.exit(f"Fehler beim Lesen: {e}")
    if result is None:
        print("Abgebrochen.")
        return
    src, dst, jobs, orphans = result
    if orphans:
        print(f"Verwaiste MP3s im Ziel ({len(orphans)}), nichts wird gelöscht:")
        for o in orphans:
            print("  " + printable(o))
    if not jobs:
        print("Nichts zu tun, im Ziel fehlt nichts.")
        if cfg["playlist"]:
            print(playlist_status(dst))
        return

    errors = []
    pool = ThreadPoolExecutor(max_workers=cfg["workers"])
    qargs = QUALITIES[cfg["quality"]][1]
    futures = {pool.submit(convert, s, t, qargs, over, cfg["loudness"]): s
               for s, t, over in jobs}
    try:
        for n, fut in enumerate(as_completed(futures), 1):
            source, err = futures[fut], fut.result()
            status = "FEHLER" if err else "ok"
            print(f"[{n}/{len(jobs)}] {status}: {printable(source.relative_to(src))}")
            if err:
                errors.append(f"{printable(source)}: {printable(err)}")
    except KeyboardInterrupt:
        print("\nAbbruch, räume auf ...")
        pool.shutdown(cancel_futures=True)
        sys.exit(130)
    pool.shutdown()

    print(f"\nFertig: {len(jobs) - len(errors)} erstellt, {len(errors)} Fehler.")
    if cfg["playlist"]:
        print(playlist_status(dst))
    if errors:
        print("\n".join(errors))
        if write_log(errors):
            print(f"Protokoll: {LOGFILE}")
        sys.exit(1)


if __name__ == "__main__":
    main()
