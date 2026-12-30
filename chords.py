"""Chord engine: maps a scale degree (0-6) to a diatonic chord, like the HiChord's 7 buttons."""
from dataclasses import dataclass
from typing import List, Optional, Tuple

# A note number >= BASS_FLAG means "bass voice for note (n - BASS_FLAG)". Everything that moves note
# numbers around (engine, looper, synth) treats them as plain ints, so bass voices ride along for free.
BASS_FLAG = 1000
ACCENT_FLAG = 2000  # n >= this: a second, phase-locked voice on note (n - ACCENT_FLAG), which makes that note louder for one step

NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]

SCALES = {
    "Major": [0, 2, 4, 5, 7, 9, 11],
    "Minor": [0, 2, 3, 5, 7, 8, 10],
    "Dorian": [0, 2, 3, 5, 7, 9, 10],
    "Mixolydian": [0, 2, 4, 5, 7, 9, 10],
    "Lydian": [0, 2, 4, 6, 7, 9, 11],
    "Phrygian": [0, 1, 3, 5, 7, 8, 10],
}
SCALE_NAMES = list(SCALES)

# Intervals from the root -> chord suffix
CHORD_SUFFIX = {
    (0, 4, 7): "",
    (0, 3, 7): "m",
    (0, 3, 6): "dim",
    (0, 4, 8): "aug",
    (0, 5, 7): "sus4",
    (0, 2, 7): "sus2",
    (0, 4, 7, 11): "maj7",
    (0, 4, 7, 10): "7",
    (0, 3, 7, 10): "m7",
    (0, 3, 7, 11): "mMaj7",
    (0, 3, 6, 10): "m7b5",
    (0, 3, 6, 9): "dim7",
    (0, 5, 7, 10): "7sus4",
    (0, 2, 7, 10): "7sus2",
    (0, 5, 7, 11): "maj7sus4",
    (0, 2, 7, 11): "maj7sus2",
}


@dataclass(frozen=True)
class Modifiers:
    """What the joystick is doing when a chord button is pressed."""
    seventh: bool = False
    sus: Optional[str] = None  # None, "sus2" or "sus4"
    add9: bool = False


@dataclass(frozen=True)
class Chord:
    name: str
    notes: Tuple[int, ...]  # MIDI note numbers, low to high

    @property
    def note_names(self) -> List[str]:
        return [NOTE_NAMES[n % 12] for n in self.notes]


def _scale_note(tonic: int, intervals: List[int], index: int) -> int:
    """MIDI note for a scale index; indexes past 6 wrap up into the next octave."""
    octave, i = divmod(index, len(intervals))
    return tonic + intervals[i] + 12 * octave


LUSH_OFFSETS = (0, 4, 7, 9, 13, 15)  # scale steps above the root: root, 5th, octave, 3rd, 7th, 9th (open 9th voicing measured from the clip)


def _lush_chord(key: int, scale: str, degree: int, mods: Modifiers) -> Chord:
    intervals = SCALES[scale]
    tonic = 48 + key
    root0 = _scale_note(tonic, intervals, degree)
    shift = 0
    while root0 + shift > 49:
        shift -= 12
    while root0 + shift < 38:
        shift += 12
    third = degree + (1 if mods.sus == "sus2" else 3 if mods.sus == "sus4" else 2) + 7
    steps = [degree + o for o in LUSH_OFFSETS]
    steps[3] = third
    notes = sorted(_scale_note(tonic, intervals, i) + shift for i in steps)
    root = notes[0]
    tri = tuple(_scale_note(tonic, intervals, degree + o) - root0 for o in (0, 2, 4)) if not mods.sus else None
    seventh = _scale_note(tonic, intervals, degree + 6) - root0
    suffix = CHORD_SUFFIX.get(tri, "") if tri else (mods.sus or "")
    if suffix == "":
        suffix = "maj9" if seventh == 11 else "9"
    elif suffix == "m":
        suffix = "m9" if seventh == 10 else "m(maj9)"
    else:
        suffix += "9"
    return Chord(name=NOTE_NAMES[root % 12] + suffix, notes=tuple(notes))


def build_chord(key: int, scale: str, degree: int, mods: Modifiers = Modifiers(), lush: bool = False) -> Chord:
    """key: 0-11 (C=0). degree: 0-6 (Nashville 1-7 minus one). lush: open 9th voicing (always includes the 7th and 9th)."""
    if lush:
        return _lush_chord(key, scale, degree, mods)
    intervals = SCALES[scale]
    tonic = 48 + key  # C3-B3; chords sit around the middle of the keyboard

    if mods.sus == "sus2":
        second = degree + 1
    elif mods.sus == "sus4":
        second = degree + 3
    else:
        second = degree + 2

    idxs = [degree, second, degree + 4]
    if mods.seventh:
        idxs.append(degree + 6)

    core = [_scale_note(tonic, intervals, i) for i in idxs]
    root = core[0]
    rel = tuple(n - root for n in core)
    suffix = CHORD_SUFFIX.get(rel)
    if suffix is None:  # non-standard stack (e.g. sus on a mode's odd degree): label by modifier
        suffix = (mods.sus or "") + ("7" if mods.seventh else "")
    name = NOTE_NAMES[root % 12] + suffix

    notes = list(core)
    if mods.add9:
        notes.append(_scale_note(tonic, intervals, degree + 8))
        name += "add9"

    return Chord(name=name, notes=tuple(sorted(notes)))
