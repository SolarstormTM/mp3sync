# mp3sync

Vergleicht eine Musiksammlung in hoher Qualität mit ihrer MP3-Kopie und erzeugt fehlende MP3s. Die Verzeichnisstruktur bleibt erhalten. Es gibt eine ncurses-Oberfläche für das Terminal und eine grafische Oberfläche (Tkinter).

## Funktionen

- Fehlende Titel per ffmpeg als MP3 erzeugen (Standard: 192 kbit/s)
- Qualität wählbar: 128, 192, 256, 320 kbit/s CBR oder VBR V2/V0
- Parallele Konvertierung mehrerer Dateien
- Cover-Dateien mitkopieren
- Optional: neuere Quelldateien erneut konvertieren
- Optional: Dateinamen für FAT32/exFAT anpassen
- Optional: Lautstärke angleichen (ca. -16 LUFS)
- Optional: Playlist `mp3sync.m3u` im Zielordner
- Verwaiste MP3s im Ziel anzeigen (es wird nichts gelöscht)
- Einstellungen merken, Fehlerprotokoll
- GUI mit Dark Mode nach Systemeinstellung

## Voraussetzungen

- Python 3.9 oder neuer
- ffmpeg mit `libmp3lame`
- Tkinter (nur für die GUI)

Debian/Ubuntu:

```bash
sudo apt install python3 python3-tk ffmpeg
```

Entwickelt und getestet unter Linux. Windows und macOS sind ungetestet.

## Start

Beide Dateien müssen im selben Ordner liegen, da die GUI `mp3sync.py` importiert.

```bash
python3 mp3sync.py       # Terminal (ncurses)
python3 mp3sync_gui.py   # grafische Oberfläche
```

## Bedienung

### Terminal

1. Quellordner wählen, danach den Zielordner
2. Einstellungen anpassen und auf `WEITER` gehen
3. Liste prüfen und mit `s` starten

| Taste | Funktion |
|---|---|
| `↑` `↓` / `k` `j` | Auswahl bewegen |
| `Enter` / `→` | Ordner öffnen, Eintrag wählen oder umschalten |
| `←` | übergeordneter Ordner |
| `s` | Ordner wählen bzw. starten |
| `n` | neuen Ordner anlegen |
| `.` | versteckte Ordner ein-/ausblenden |
| `+` `-` | Anzahl paralleler Konvertierungen |
| `q` | beenden |

### GUI

1. Quelle und Ziel wählen
2. Qualität und Einstellungen festlegen
3. **Vergleichen**, Liste prüfen, dann **Starten**

**Abbrechen** startet keine weiteren Dateien mehr. Laufende Konvertierungen werden noch beendet.

## Wie verglichen wird

- Maßgeblich sind relativer Pfad und Dateiname ohne Endung, Groß-/Kleinschreibung wird ignoriert. `Album/01 Song.flac` entspricht `Album/01 Song.mp3`.
- Umbenannte oder verschobene Dateien werden als neu erkannt.
- Vorhandene, nicht leere MP3s werden nur überschrieben, wenn „Neu konvertieren, wenn Quelle neuer“ aktiv ist.
- Liegt ein Titel in mehreren Formaten vor, wird nur eine MP3 erzeugt (FLAC hat Vorrang).
- MP3s aus der Quelle werden unverändert kopiert, außer die Lautstärkeanpassung ist aktiv.
- Versteckte Dateien werden ignoriert.
- Quelle und Ziel dürfen nicht ineinander liegen.

Unterstützte Endungen: `flac`, `wav`, `aiff`, `aif`, `alac`, `ape`, `wv`, `dsf`, `dff`, `m4a`, `ogg`, `opus`, `aac`, `wma`, `mp3`

## Hinweise

- **Cover:** `.jpg`, `.jpeg` und `.png`, deren Name mit `cover`, `folder`, `front` oder `albumart` beginnt. Vorhandene Bilder im Ziel werden nicht ersetzt.
- **Lautstärke:** wirkt nur auf neu erzeugte oder ersetzte Dateien und kann die Dynamik verändern.
- **FAT32/exFAT:** Die Option am besten nicht nachträglich umschalten, sonst können doppelte Dateien entstehen.
- **Playlist:** `mp3sync.m3u` (UTF-8, relative Pfade) wird jedes Mal neu geschrieben.

## Dateien im Benutzerverzeichnis

| Datei | Inhalt |
|---|---|
| `~/.config/mp3sync.json` | gespeicherte Einstellungen |
| `~/mp3sync-fehler.log` | Fehlerprotokoll |

## Lizenz

Copyright (C) 2026 Lars

Dieses Programm ist freie Software. Du kannst es unter den Bedingungen der GNU General Public License, Version 3 oder (nach deiner Wahl) jeder späteren Version, weitergeben und/oder verändern. Es wird ohne jede Gewährleistung bereitgestellt. Den vollständigen Text findest du in [LICENSE](LICENSE).
