# Launchpad Mini MK3 Stylophone Beat Instrument

Dieses Repository enthält ein Python-Skript, mit dem du deinen Novation
Launchpad Mini MK3 in ein virtuelles Stylophone mit eingebautem Beat-Looper
verwandelst. Das Skript verwendet `sounddevice` für die Audioausgabe und `mido`
für die MIDI-Kommunikation.

## Features

- **Stylophone-Synth**: Die unteren sechs Reihen des Launchpads spielen einen
  stylophone-ähnlichen Synthesizer mit weichem Attack und kurzem Release.
- **Drum-Trigger**: Reihe 7 (die zweite von oben) enthält einzelne Pads, die
  Kick, Snare oder Hi-Hat einmalig auslösen.
- **Beat-Looper**: Die obere Reihe schaltet Kick-, Snare- und Hi-Hat-Pattern an
  oder aus und erlaubt eine einfache Tempo-Steuerung.
- **LED-Feedback**: Falls ein MIDI-Out-Port zum Launchpad geöffnet wird, erhältst
  du farbige Rückmeldungen für aktive Loops.

## Voraussetzungen

- Python 3.9+
- [sounddevice](https://python-sounddevice.readthedocs.io/)
- [mido](https://mido.readthedocs.io/)
- [python-rtmidi](https://pypi.org/project/python-rtmidi/)
- numpy

Installiere die Abhängigkeiten zum Beispiel mit:

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## Verwendung

1. Schließe den Launchpad Mini MK3 an und versetze ihn in den Custom-Modus (falls
   nötig).
2. Starte das Skript:

   ```bash
   python stylophone_launchpad.py
   ```

   Falls mehrere MIDI-Geräte verbunden sind, kannst du mit
   `--midi-in "PORTNAME"` bzw. `--midi-out "PORTNAME"` explizit einen Port
   auswählen. Die verfügbaren Portnamen werden beim Start gelistet.

3. Spiele die unteren sechs Reihen als Stylophone. Die Noten liegen auf einer
   C-Dur-Skala, jede Reihe entspricht einer Oktave.
4. Die zweite Reihe von oben löst per Pad Kick, Snare oder Hi-Hat sofort aus.
5. Die oberste Reihe schaltet Loops:

   - Pad 1: Kick-Pattern an/aus
   - Pad 2: Snare-Pattern an/aus
   - Pad 3: Hi-Hat-Pattern an/aus
   - Pad 5: Tempo +5 BPM
   - Pad 6: Tempo −5 BPM

6. Beende das Programm mit `Strg+C`.

## MIDI-Mapping

Die Umsetzung basiert auf der üblichen Launchpad-MK3-Belegung, bei der die
Pads Notenwerte mit Zehnerstelle = Reihe und Einerstelle = Spalte senden.
Solltest du ein anderes Layout verwenden, passe die Funktion
`parse_launchpad_position` entsprechend an.

## Audio-Hinweise

Das Skript erzeugt den Synthesizer-Klang und die Drums direkt in Python. Auf
Systemen mit hoher Latenz solltest du die Option `--sample-rate` anpassen oder
kleinere Blockgrößen in `SynthEngine` konfigurieren. Falls dein Audio-Backend
andere Einstellungen benötigt, editiere die Parameter beim Erstellen des
`sounddevice.OutputStream`.

## Lizenz

Dieses Projekt steht unter der MIT-Lizenz. Siehe [LICENSE](LICENSE).
