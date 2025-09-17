"""
Launchpad Mini MK3 controlled stylophone beat instrument.

This module implements a simple stylophone-style synthesizer that can be
played from the Launchpad Mini MK3 grid. The top row of the grid can be used
as a lightweight beat looper for kick, snare, and hi-hat patterns while the
remaining rows trigger melodic notes.

Usage
-----
$ python stylophone_launchpad.py

Optional arguments let you pick specific MIDI ports or customise the starting
tempo. See ``python stylophone_launchpad.py --help``.

Requirements
------------
* numpy
* sounddevice
* mido
* python-rtmidi (to give mido access to your MIDI ports)

The script is structured to degrade gracefully when the Launchpad is not
connected; it prints available MIDI port names so you can choose the correct
one.
"""
from __future__ import annotations

import argparse
import math
import threading
import time
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional

import mido
import numpy as np
import sounddevice as sd


# --------------------------- Synth Engine ---------------------------------- #


@dataclass
class ToneVoice:
    """Stylophone voice built around a square/saw hybrid waveform.

    The voice uses a short attack and release envelope so multiple notes can be
    layered without clicks. The square component keeps the classic stylophone
    flavour while a small saw component adds brightness.
    """

    note_id: int
    frequency: float
    velocity: int
    sample_rate: int
    attack_time: float = 0.01
    release_time: float = 0.2
    pulse_width: float = 0.5

    def __post_init__(self) -> None:
        self._phase = 0.0
        self._amplitude = 0.7 * (self.velocity / 127.0)
        self._samples_elapsed = 0
        self._attack_samples = max(1, int(self.attack_time * self.sample_rate))
        self._release_samples = max(1, int(self.release_time * self.sample_rate))
        self._release_start_sample: Optional[int] = None
        self._release_start_level: float = self._amplitude
        self.active = True

    def release(self) -> None:
        if self._release_start_sample is None:
            self._release_start_sample = self._samples_elapsed
            self._release_start_level = self._current_level()

    def _current_level(self) -> float:
        """Return current envelope level for the latest generated sample."""
        if self._samples_elapsed < self._attack_samples:
            return self._amplitude * (self._samples_elapsed / self._attack_samples)
        if self._release_start_sample is None:
            return self._amplitude
        elapsed_release = self._samples_elapsed - self._release_start_sample
        if elapsed_release >= self._release_samples:
            return 0.0
        return self._release_start_level * (
            1.0 - elapsed_release / self._release_samples
        )

    def render(self, frames: int) -> np.ndarray:
        indices = np.arange(frames)
        global_indices = self._samples_elapsed + indices
        # Envelope calculation
        env = np.full(frames, self._amplitude, dtype=np.float32)
        attack_mask = global_indices < self._attack_samples
        if np.any(attack_mask):
            env[attack_mask] = self._amplitude * (
                global_indices[attack_mask] / self._attack_samples
            )
        if self._release_start_sample is not None:
            release_indices = global_indices - self._release_start_sample
            release_mask = release_indices >= 0
            if np.any(release_mask):
                release_env = np.clip(
                    1.0 - release_indices[release_mask] / self._release_samples,
                    0.0,
                    1.0,
                )
                env[release_mask] = self._release_start_level * release_env
                if release_indices[release_mask][-1] >= self._release_samples:
                    self.active = False
        # Waveform calculation: mostly square with gentle saw tilt
        phase_increment = self.frequency / self.sample_rate
        phases = (self._phase + phase_increment * indices) % 1.0
        saw = 2.0 * phases - 1.0
        square = np.where(phases < self.pulse_width, 1.0, -1.0)
        waveform = 0.8 * square + 0.2 * saw
        samples = waveform * env
        self._phase = (self._phase + phase_increment * frames) % 1.0
        self._samples_elapsed += frames
        if self._release_start_sample is not None:
            if (
                self._samples_elapsed - self._release_start_sample
            ) >= self._release_samples:
                self.active = False
        return samples.astype(np.float32)


class DrumVoice:
    """Simple sample-based drum voice for kick, snare, and hats."""

    def __init__(self, samples: np.ndarray, sample_rate: int) -> None:
        self.samples = samples.astype(np.float32)
        self.sample_rate = sample_rate
        self.position = 0
        self.active = True

    def render(self, frames: int) -> np.ndarray:
        end_pos = min(self.position + frames, len(self.samples))
        chunk = self.samples[self.position : end_pos]
        if len(chunk) < frames:
            padding = np.zeros(frames - len(chunk), dtype=np.float32)
            chunk = np.concatenate([chunk, padding])
            self.active = False
        self.position = end_pos
        return chunk


class SynthEngine:
    """Mixes melodic and percussive voices and streams audio using sounddevice."""

    def __init__(self, sample_rate: int = 44100, block_size: int = 256) -> None:
        self.sample_rate = sample_rate
        self.block_size = block_size
        self._lock = threading.Lock()
        self._voices: List[ToneVoice | DrumVoice] = []
        self._note_voice_map: Dict[int, ToneVoice] = {}
        self._stream = sd.OutputStream(
            samplerate=self.sample_rate,
            blocksize=self.block_size,
            channels=1,
            dtype="float32",
            callback=self._audio_callback,
        )
        self._stream.start()

    def close(self) -> None:
        self._stream.stop()
        self._stream.close()

    def _audio_callback(self, outdata, frames, time_info, status) -> None:  # type: ignore[override]
        if status:
            print("Audio callback status:", status)
        mix = np.zeros(frames, dtype=np.float32)
        with self._lock:
            remaining: List[ToneVoice | DrumVoice] = []
            for voice in self._voices:
                samples = voice.render(frames)
                mix += samples
                if getattr(voice, "active", False):
                    remaining.append(voice)
                elif isinstance(voice, ToneVoice):
                    self._note_voice_map.pop(voice.note_id, None)
            self._voices = remaining
        mix = np.clip(mix, -0.95, 0.95)
        outdata[:, 0] = mix

    def trigger_note(self, note_id: int, frequency: float, velocity: int) -> None:
        voice = ToneVoice(note_id=note_id, frequency=frequency, velocity=velocity, sample_rate=self.sample_rate)
        with self._lock:
            self._voices.append(voice)
            self._note_voice_map[note_id] = voice

    def release_note(self, note_id: int) -> None:
        with self._lock:
            voice = self._note_voice_map.get(note_id)
            if voice is not None:
                voice.release()

    def trigger_drum(self, kind: str) -> None:
        samples = DrumSoundLibrary.sample(kind, self.sample_rate)
        voice = DrumVoice(samples, self.sample_rate)
        with self._lock:
            self._voices.append(voice)


class DrumSoundLibrary:
    """Generates procedural drum sounds on demand."""

    @staticmethod
    def sample(kind: str, sample_rate: int) -> np.ndarray:
        if kind == "kick":
            return DrumSoundLibrary._kick(sample_rate)
        if kind == "snare":
            return DrumSoundLibrary._snare(sample_rate)
        if kind == "hat":
            return DrumSoundLibrary._hat(sample_rate)
        raise ValueError(f"Unknown drum kind: {kind}")

    @staticmethod
    def _kick(sample_rate: int) -> np.ndarray:
        duration = 0.5
        t = np.linspace(0.0, duration, int(sample_rate * duration), endpoint=False)
        freq_start, freq_end = 120.0, 40.0
        freq_curve = freq_end + (freq_start - freq_end) * np.exp(-6.0 * t)
        phase = np.cumsum(freq_curve) / sample_rate
        wave = np.sin(2 * math.pi * phase)
        envelope = np.exp(-6.5 * t)
        return (wave * envelope * 0.9).astype(np.float32)

    @staticmethod
    def _snare(sample_rate: int) -> np.ndarray:
        duration = 0.35
        t = np.linspace(0.0, duration, int(sample_rate * duration), endpoint=False)
        noise = np.random.uniform(-1.0, 1.0, size=t.shape)
        envelope = np.exp(-12.0 * t)
        tone = np.sin(2 * math.pi * 190.0 * t) * np.exp(-18.0 * t)
        return (0.6 * noise * envelope + 0.3 * tone).astype(np.float32)

    @staticmethod
    def _hat(sample_rate: int) -> np.ndarray:
        duration = 0.2
        t = np.linspace(0.0, duration, int(sample_rate * duration), endpoint=False)
        noise = np.random.uniform(-1.0, 1.0, size=t.shape)
        envelope = np.exp(-25.0 * t)
        highpassed = noise - np.convolve(noise, np.ones(5) / 5.0, mode="same")
        return (0.4 * highpassed * envelope).astype(np.float32)


# --------------------------- Beat Engine ----------------------------------- #


class BeatLooper:
    """Runs a lightweight loop that can trigger drums at a fixed tempo."""

    def __init__(self, synth: SynthEngine, tempo: int = 110) -> None:
        self.synth = synth
        self.tempo = tempo
        self._patterns: Dict[str, List[int]] = {
            "kick": [1, 0, 0, 0, 1, 0, 0, 0],
            "snare": [0, 0, 1, 0, 0, 0, 1, 0],
            "hat": [1, 1, 1, 1, 1, 1, 1, 1],
        }
        self._active: Dict[str, bool] = {"kick": True, "snare": False, "hat": False}
        self._stop_event = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def set_tempo(self, tempo: int) -> None:
        tempo = max(60, min(tempo, 200))
        print(f"Setting tempo to {tempo} BPM")
        self.tempo = tempo

    def toggle(self, kind: str) -> bool:
        if kind not in self._active:
            raise ValueError(f"Unknown loop '{kind}'")
        self._active[kind] = not self._active[kind]
        state = "ON" if self._active[kind] else "OFF"
        print(f"Loop '{kind}' toggled {state}")
        return self._active[kind]

    def stop(self) -> None:
        self._stop_event.set()
        self._thread.join(timeout=1.0)

    def _run(self) -> None:
        step = 0
        while not self._stop_event.is_set():
            start_time = time.perf_counter()
            for kind, pattern in self._patterns.items():
                if self._active.get(kind) and pattern[step % len(pattern)]:
                    self.synth.trigger_drum(kind)
            step = (step + 1) % 64
            step_duration = 60.0 / self.tempo / 2.0  # eighth note resolution
            elapsed = time.perf_counter() - start_time
            time_to_sleep = max(0.0, step_duration - elapsed)
            time.sleep(time_to_sleep)


# --------------------------- Launchpad Controller -------------------------- #


def midi_note_to_frequency(note: int) -> float:
    return 440.0 * (2 ** ((note - 69) / 12))


def parse_launchpad_position(note: int) -> Optional[tuple[int, int]]:
    """Translate Launchpad Mini MK3 note numbers to grid coordinates.

    The grid emits note numbers such as 11, 12, ..., 88. The tens digit encodes
    the row, the units digit the column. Returns ``None`` when the mapping does
    not look like a grid button (e.g. for scene launch buttons).
    """

    row = note // 10 - 1
    col = note % 10 - 1
    if 0 <= row <= 7 and 0 <= col <= 7:
        return row, col
    return None


class LaunchpadStylophone:
    """Main application class tying MIDI handling and audio synthesis together."""

    SCALE = [0, 2, 4, 5, 7, 9, 11, 12]  # C major stylophone-like layout

    def __init__(
        self,
        midi_in_name: Optional[str] = None,
        midi_out_name: Optional[str] = None,
        tempo: int = 110,
        sample_rate: int = 44100,
    ) -> None:
        self.synth = SynthEngine(sample_rate=sample_rate)
        self.looper = BeatLooper(self.synth, tempo=tempo)
        self._midi_in = self._open_input(midi_in_name)
        self._midi_out = self._open_output(midi_out_name)
        self._base_note = 60  # Middle C
        self._tempo = tempo
        print("Connected to MIDI input:", self._midi_in.name)
        if self._midi_out:
            print("Connected to MIDI output:", self._midi_out.name)
            self._initialise_grid()

    def close(self) -> None:
        print("Closing stylophone...")
        self.looper.stop()
        self.synth.close()
        self._midi_in.close()
        if self._midi_out is not None:
            self._midi_out.close()

    # ------------------- MIDI port helpers ------------------- #

    @staticmethod
    def _open_input(name: Optional[str]) -> mido.ports.BaseInput:
        available = mido.get_input_names()
        if not available:
            raise RuntimeError("No MIDI input ports available")
        if name is None:
            for port in available:
                if "Launchpad" in port and "Mini" in port:
                    name = port
                    break
            if name is None:
                print("Available MIDI inputs:")
                for port in available:
                    print("  -", port)
                name = available[0]
                print(f"Defaulting to '{name}'")
        if name not in available:
            raise RuntimeError(f"MIDI input '{name}' not found. Available: {available}")
        return mido.open_input(name)

    @staticmethod
    def _open_output(name: Optional[str]) -> Optional[mido.ports.BaseOutput]:
        available = mido.get_output_names()
        if not available:
            return None
        if name is None:
            for port in available:
                if "Launchpad" in port and "Mini" in port:
                    name = port
                    break
        if name and name in available:
            return mido.open_output(name)
        return None

    # ---------------------- LED feedback ---------------------- #

    def _send_led(self, note: int, colour: int) -> None:
        if self._midi_out is None:
            return
        msg = mido.Message("note_on", note=note, velocity=colour)
        self._midi_out.send(msg)

    def _initialise_grid(self) -> None:
        # Clear grid
        for note in range(11, 89):
            if parse_launchpad_position(note) is not None:
                self._send_led(note, 0)
        # Light up default active loops
        for col, kind in enumerate(["kick", "snare", "hat"]):
            if self.looper._active.get(kind):
                note = 80 + col + 1
                self._send_led(note, 20)

    # -------------------- Message handling -------------------- #

    def run(self) -> None:
        print("Ready! Use the lower six rows for stylophone notes.")
        print("Top row (row 8) columns 1-3 toggle kick, snare, hat loops.")
        print("Top row column 5 increases tempo, column 6 decreases tempo.")
        try:
            for msg in self._midi_in:
                self._handle_message(msg)
        except KeyboardInterrupt:
            print("Interrupted by user")
        finally:
            self.close()

    def _handle_message(self, msg: mido.Message) -> None:
        if msg.type not in {"note_on", "note_off"}:
            return
        pos = parse_launchpad_position(msg.note)
        if pos is None:
            return
        row, col = pos
        if msg.type == "note_on" and msg.velocity > 0:
            if row <= 5:
                midi_note = self._pad_to_midi(row, col)
                frequency = midi_note_to_frequency(midi_note)
                self.synth.trigger_note(msg.note, frequency, msg.velocity)
            elif row == 6:
                self._handle_expression_pad(col)
            elif row == 7:
                self._handle_top_row(col)
        else:
            self.synth.release_note(msg.note)

    def _pad_to_midi(self, row: int, col: int) -> int:
        degree = self.SCALE[col % len(self.SCALE)]
        octave = row
        return self._base_note + degree + 12 * octave

    def _handle_expression_pad(self, col: int) -> None:
        if col == 0:
            self._base_note = max(36, self._base_note - 12)
            print("Base note shifted down an octave:", self._base_note)
        elif col == 1:
            self._base_note = min(84, self._base_note + 12)
            print("Base note shifted up an octave:", self._base_note)
        elif col == 3:
            self.synth.trigger_drum("kick")
        elif col == 4:
            self.synth.trigger_drum("snare")
        elif col == 5:
            self.synth.trigger_drum("hat")

    def _handle_top_row(self, col: int) -> None:
        if col in {0, 1, 2}:
            kind = ["kick", "snare", "hat"][col]
            active = self.looper.toggle(kind)
            if self._midi_out is not None:
                note = 80 + col + 1
                self._send_led(note, 50 if active else 5)
        elif col == 4:
            self.looper.set_tempo(self._tempo + 5)
            self._tempo = self.looper.tempo
        elif col == 5:
            self.looper.set_tempo(self._tempo - 5)
            self._tempo = self.looper.tempo


# ------------------------------ CLI entry ---------------------------------- #


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Launchpad Mini MK3 stylophone beat instrument")
    parser.add_argument("--midi-in", dest="midi_in", help="Name of the MIDI input port", default=None)
    parser.add_argument("--midi-out", dest="midi_out", help="Name of the MIDI output port", default=None)
    parser.add_argument("--tempo", type=int, default=110, help="Initial tempo for the beat looper")
    parser.add_argument("--sample-rate", type=int, default=44100, help="Audio sample rate")
    return parser


def main(args: Optional[Iterable[str]] = None) -> None:
    parser = build_arg_parser()
    parsed = parser.parse_args(args=args)
    try:
        app = LaunchpadStylophone(
            midi_in_name=parsed.midi_in,
            midi_out_name=parsed.midi_out,
            tempo=parsed.tempo,
            sample_rate=parsed.sample_rate,
        )
    except Exception as exc:
        parser.error(str(exc))
        return
    app.run()


if __name__ == "__main__":
    main()
