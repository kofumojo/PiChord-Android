"""HiChord-style chord synth engine (numpy + scipy + sounddevice).

Signal path (modelled on what Pocket Audio publishes about the HiChord's engine):
  layered oscillators per note (saw / square / triangle / sine / 2-op FM, band-limited with PolyBLEP)
  -> ADSR per note -> tremolo (LFO) -> resonant low-pass filter (LFO-modulated)
  -> stereo chorus -> ping-pong delay -> Freeverb-style stereo reverb -> soft limiter

This is an original implementation tuned by ear-style defaults, not the HiChord's firmware,
so it will sound *in the same family*, not identical. Tweak the PRESETS below to taste.
"""
import threading
import time
from dataclasses import dataclass, field
from typing import List, Tuple

import numpy as np
from scipy.signal import lfilter

from chords import ACCENT_FLAG, BASS_FLAG  # note numbers >= this are bass voices, rendered with preset.bass_osc


# --------------------------------------------------------------------------- presets
@dataclass
class Preset:
    name: str
    osc: List[Tuple[str, float, float]]  # (wave, gain, detune in cents)
    attack: float = 0.01
    decay: float = 0.5
    sustain: float = 0.7
    release: float = 0.4
    cutoff: float = 4000.0  # Hz
    lowcut: float = 0.0  # high-pass corner in Hz (0 = off)
    resonance: float = 0.8  # filter Q
    lfo_rate: float = 0.35  # Hz
    trem_depth: float = 0.0  # 0-1
    filt_lfo: float = 0.0  # octaves of cutoff sweep
    chorus: float = 0.0  # 0-1
    delay_mix: float = 0.0
    delay_time: float = 0.375  # seconds
    delay_fb: float = 0.35
    reverb_mix: float = 0.2  # 0-1
    reverb_size: float = 0.8  # 0-1
    fm_ratio: int = 2  # integer keeps FM phase-coherent
    fm_index: float = 0.0
    bass_osc: List[Tuple[str, float, float]] = field(default_factory=list)  # layers for the bass voice (one octave under the chord)
    glide: float = 0.0  # seconds: time constant of the slide between chords (0 = off)
    drag: float = 0.0  # seconds for a released chord to fade by 20 dB; it rings on until the next chord (0 = use release)
    choke: float = 0.12  # seconds: how fast leftover fading notes die when the next chord is pressed (only with drag)
    gate: float = 0.0  # note length as a fraction of a Repeat/Arp step (0 = engine default); the app passes it to the engine
    stereo: bool = False  # per-note panning measured from the clip: chord notes sit left (low) -> centre-ish (high), bass sits right
    bass_pan_db: float = -11.5  # stereo only: left minus right level of the bass voice (negative = right)
    pan_lo_db: float = 5.7  # stereo only: left minus right level of the chord below pan_split (the clip's low chord leans left)
    pan_hi_db: float = -1.5  # ... and above it (the upper harmonics sit about centre)
    pan_split: float = 700.0
    harm_p: float = 1.0  # 'tsaw' oscillator: harmonic k has amplitude k**-harm_p (1.0 = ordinary saw; lower = brighter)
    tilt_db_oct: float = 0.0  # chord notes get quieter by this many dB per octave above C4 (and louder below)
    pattern: bool = False  # Chord Repeat steps through accents on the chord's upper notes ("buh bum bah bum beh")
    accent_gain: float = 1.5  # level of the accent's extra voice relative to a normal note
    trim: float = 1.0  # per-sound output level trim (linear)
    lush: bool = False  # build chords with the open 9th voicing
    cycle: bool = False  # holding a key walks through related chords


PRESETS = [
    Preset(  # measured from a clip of the real HiChord: one clean saw per note (no detune), sine bass, glide
        "HiChord",
        osc=[("saw", 1.0, 0.0), ("triangle", 0.22, 0.0)],
        bass_osc=[("sine", 2.2, 0.0)],
        attack=0.005, decay=0.15, sustain=0.90, release=0.25,
        cutoff=8000, resonance=0.55, glide=0.05, drag=4.0, choke=0.12,
        chorus=0.0, reverb_mix=0.05, reverb_size=0.45,
    ),
    Preset(  # second clip: plain saw, strong sine bass, held chords, wide stereo (chord left, bass right)
        "PiChord Wavey",
        osc=[("tsaw", 1.0, 0.0)],
        bass_osc=[("sine", 2.6, 0.0), ("saw", 0.8, 0.0)],
        # clip: 4 Hz retrigger (1/8 notes at 120 BPM): each repeat dips ~6-7 dB for ~10 ms then recovers over ~25 ms
        attack=0.020, decay=0.15, sustain=1.0, release=0.022,
        cutoff=8500, resonance=0.64, glide=0.04, drag=0.0, choke=0.10, gate=0.96,
        chorus=0.0, reverb_mix=0.04, reverb_size=0.4,
        stereo=True, bass_pan_db=-11.5, pan_lo_db=6.2, pan_hi_db=-2.5, pan_split=700.0,
        harm_p=0.76, tilt_db_oct=1.0, trim=0.26, lush=True, cycle=True, pattern=True,
    ),
    Preset(  # lush, slow, shimmering: the "heavenly" one
        "Heavenly",
        osc=[("saw", 0.45, -9), ("saw", 0.45, 9), ("triangle", 0.55, 0), ("sine", 0.30, 1200), ("sine", 0.30, -1200)],
        attack=0.30, decay=1.2, sustain=0.80, release=1.8,
        cutoff=2600, resonance=0.9, lfo_rate=0.22, trem_depth=0.10, filt_lfo=0.35,
        chorus=0.75, delay_mix=0.16, delay_time=0.42, delay_fb=0.38,
        reverb_mix=0.45, reverb_size=0.92,
    ),
    Preset(  # soft electric-piano-ish
        "Warm Keys",
        osc=[("triangle", 0.7, -4), ("triangle", 0.7, 4), ("saw", 0.25, 0), ("sine", 0.3, -1200)],
        attack=0.008, decay=0.9, sustain=0.45, release=0.55,
        cutoff=3200, resonance=0.7, trem_depth=0.12, lfo_rate=4.8,
        chorus=0.45, reverb_mix=0.22, reverb_size=0.75,
    ),
    Preset(  # FM bell / glass
        "Glass Bell",
        osc=[("fm", 0.8, 0), ("fm", 0.5, 6), ("sine", 0.25, 1200)],
        attack=0.003, decay=1.6, sustain=0.20, release=1.6,
        cutoff=9000, resonance=0.6, chorus=0.35,
        delay_mix=0.2, delay_time=0.33, delay_fb=0.42,
        reverb_mix=0.38, reverb_size=0.88, fm_ratio=3, fm_index=1.6,
    ),
    Preset(  # short and bright
        "Soft Pluck",
        osc=[("saw", 0.6, -6), ("saw", 0.6, 6), ("square", 0.2, 0)],
        attack=0.002, decay=0.35, sustain=0.10, release=0.3,
        cutoff=2400, resonance=1.2, chorus=0.25,
        delay_mix=0.24, delay_time=0.28, delay_fb=0.33,
        reverb_mix=0.2, reverb_size=0.7,
    ),
    Preset(  # classic detuned saw synth
        "Super Saw",
        osc=[("saw", 0.5, -14), ("saw", 0.5, -5), ("saw", 0.5, 5), ("saw", 0.5, 14)],
        attack=0.01, decay=0.4, sustain=0.85, release=0.5,
        cutoff=5200, resonance=1.0, chorus=0.55, reverb_mix=0.2,
    ),
    Preset(  # clean sine, tremolo
        "Pure Sine",
        osc=[("sine", 0.9, 0), ("sine", 0.35, 1200)],
        attack=0.02, decay=0.3, sustain=0.9, release=0.6,
        cutoff=12000, resonance=0.5, trem_depth=0.18, lfo_rate=5.0,
        reverb_mix=0.18,
    ),
]
PRESET_NAMES = [p.name for p in PRESETS]


def ss_butter(fc: float, sr: int):
    from scipy.signal import butter
    return butter(2, fc / (sr / 2), "low")


# --------------------------------------------------------------------------- stereo placement
def lr_gains(db: float) -> Tuple[float, float]:
    """(left, right) gains, power-normalised, from a left-minus-right level difference in dB."""
    r = 10.0 ** (-db / 20.0)  # right/left amplitude ratio
    gl = 1.0 / np.sqrt(1.0 + r * r)
    return float(gl), float(r * gl)


# --------------------------------------------------------------------------- oscillators
def _blep(ph: np.ndarray, dt: np.ndarray) -> np.ndarray:
    """PolyBLEP correction: removes most aliasing from saw/square discontinuities."""
    lo = ph < dt
    hi = ph > 1.0 - dt
    x_lo = ph / dt
    x_hi = (ph - 1.0) / dt
    return np.where(lo, x_lo + x_lo - x_lo * x_lo - 1.0, np.where(hi, x_hi * x_hi + x_hi + x_hi + 1.0, 0.0))


_TSAW: dict = {}


def _tsaw_table(p: float, kmax: int) -> np.ndarray:
    """One cycle (4096 samples + wrap) of a saw whose harmonic k has amplitude (2/pi) * k**-p, bandlimited to kmax."""
    key = (round(p, 3), kmax)
    t = _TSAW.get(key)
    if t is None:
        n = 4096
        spec = np.zeros(n // 2 + 1, dtype=complex)
        k = np.arange(1, min(kmax, n // 2 - 1) + 1)
        spec[k] = (2.0 / np.pi) * k ** (-p) * (-0.5j) * -1.0  # -(2/pi) * sin  ->  (a/2j) form below
        t = np.fft.irfft(spec * n, n)
        t = np.append(t, t[0])
        _TSAW[key] = t
    return t


def _tsaw(ph: np.ndarray, dt: np.ndarray, p: float) -> np.ndarray:
    out = np.empty_like(ph)
    for i in range(ph.shape[0]):
        kmax = max(1, int(0.45 / max(float(dt[i].max()), 1e-6)))
        kmax = 1 << (kmax.bit_length() - 1)  # power-of-two buckets: tables get reused
        t = _tsaw_table(p, kmax)
        x = ph[i] * 4096.0
        i0 = x.astype(np.int64)
        fr = x - i0
        out[i] = t[i0] * (1.0 - fr) + t[i0 + 1] * fr
    return out


def _wave(kind: str, ph: np.ndarray, dt: np.ndarray, env: np.ndarray, p: Preset) -> np.ndarray:
    if kind == "sine":
        return np.sin(2 * np.pi * ph)
    if kind == "saw":
        return 2.0 * ph - 1.0 - _blep(ph, dt)
    if kind == "tsaw":
        return _tsaw(ph, dt, p.harm_p)
    if kind == "square":
        naive = np.where(ph < 0.5, 1.0, -1.0)
        return naive + _blep(ph, dt) - _blep((ph + 0.5) % 1.0, dt)
    if kind == "triangle":
        return 4.0 * np.abs(ph - 0.5) - 1.0
    if kind == "fm":  # 2-op FM, index follows the note envelope so it gets duller as it fades
        return np.sin(2 * np.pi * ph + p.fm_index * (0.25 + 0.75 * env) * np.sin(2 * np.pi * p.fm_ratio * ph))
    raise ValueError(kind)


# --------------------------------------------------------------------------- effects
class _Chorus:
    """Two LFO-modulated delay taps, one per ear."""

    def __init__(self, sr):
        self.sr = sr
        self.mask = 4095
        self.buf = np.zeros(4096)
        self.pos = 0
        self.phase = 0.0

    def process(self, x, mix):
        F = len(x)
        n = np.arange(F)
        self.buf[(self.pos + n) & self.mask] = x
        out = []
        for offset in (0.0, 0.5):
            lfo = np.sin(2 * np.pi * (self.phase + offset + 0.27 * (n + 1) / self.sr))
            delay = (0.016 + 0.004 * lfo) * self.sr  # 12-20 ms
            rp = self.pos + n - delay
            i0 = np.floor(rp).astype(np.int64)
            fr = rp - i0
            out.append(self.buf[i0 & self.mask] * (1 - fr) + self.buf[(i0 + 1) & self.mask] * fr)
        self.phase = (self.phase + 0.27 * F / self.sr) % 1.0
        self.pos = (self.pos + F) & self.mask
        dry = x * (1.0 - 0.35 * mix)
        return dry + out[0] * 0.65 * mix, dry + out[1] * 0.65 * mix


class _Echo:
    """Ping-pong delay with a darkened feedback path."""

    def __init__(self, sr):
        self.sr = sr
        self.size = 1 << 17  # ~2.7 s at 48k
        self.mask = self.size - 1
        self.buf = np.zeros((2, self.size))
        self.pos = 0
        self.zi = np.zeros((2, 1))

    def process(self, l, r, mix, time, fb):
        D = int(max(0.02, min(time, 2.0)) * self.sr)
        x = 0.5 * (l + r)
        F = len(x)
        out = np.empty((2, F))
        i = 0
        while i < F:
            n = min(F - i, D)
            idx_w = (self.pos + np.arange(n)) & self.mask
            idx_r = (self.pos - D + np.arange(n)) & self.mask
            d = self.buf[:, idx_r]
            d, self.zi = lfilter([0.35], [1, -0.65], d, axis=1, zi=self.zi)
            self.buf[0, idx_w] = x[i:i + n] + fb * d[1]
            self.buf[1, idx_w] = fb * d[0]
            out[:, i:i + n] = d
            self.pos = (self.pos + n) & self.mask
            i += n
        return l + out[0] * mix, r + out[1] * mix


class _Comb:
    def __init__(self, size):
        self.D, self.buf, self.pos, self.zi = size, np.zeros(size), 0, np.zeros(1)

    def run(self, x, fb, damp):
        out = np.empty(len(x))
        i = 0
        while i < len(x):
            n = min(len(x) - i, self.D)
            idx = (self.pos + np.arange(n)) % self.D
            d = self.buf[idx]
            f, self.zi = lfilter([1 - damp], [1, -damp], d, zi=self.zi)
            self.buf[idx] = x[i:i + n] + fb * f
            out[i:i + n] = d
            self.pos = (self.pos + n) % self.D
            i += n
        return out


class _Allpass:
    def __init__(self, size):
        self.D, self.buf, self.pos = size, np.zeros(size), 0

    def run(self, x):
        out = np.empty(len(x))
        i = 0
        while i < len(x):
            n = min(len(x) - i, self.D)
            idx = (self.pos + np.arange(n)) % self.D
            d = self.buf[idx]
            out[i:i + n] = -x[i:i + n] + d
            self.buf[idx] = x[i:i + n] + 0.5 * d
            self.pos = (self.pos + n) % self.D
            i += n
        return out


class _Reverb:
    """Freeverb topology: 8 damped combs into 4 allpasses per channel, right channel detuned."""
    COMBS = [1116, 1188, 1277, 1356, 1422, 1491, 1557, 1617]
    ALLPASS = [556, 441, 341, 225]
    SPREAD = 23
    WET_GAIN = 4.0  # calibrated so mix=1 gives a wet level close to the dry level

    def __init__(self, sr):
        k = sr / 44100.0
        self.chans = []
        for s in (0, self.SPREAD):
            self.chans.append((
                [_Comb(int((d + s) * k)) for d in self.COMBS],
                [_Allpass(int((d + s) * k)) for d in self.ALLPASS],
            ))

    def process(self, l, r, mix, size, damp=0.3):
        fb = 0.70 + 0.28 * size
        x = 0.5 * (l + r) * 0.015
        wet = []
        for combs, aps in self.chans:
            acc = np.zeros(len(x))
            for c in combs:
                acc += c.run(x, fb, damp)
            for a in aps:
                acc = a.run(acc)
            wet.append(acc * self.WET_GAIN)
        return l + wet[0] * mix, r + wet[1] * mix


# --------------------------------------------------------------------------- voice + engine


class _Voice:
    __slots__ = ("key", "note", "bass", "accent", "fcur", "ftgt", "phases", "stage", "level", "rel_rate", "rel_tau", "gen", "choked", "off_t")

    def __init__(self, key, preset, rng):
        self.accent = key >= ACCENT_FLAG
        self.bass = BASS_FLAG <= key < ACCENT_FLAG
        self.set_key(key)
        self.fcur = self.ftgt
        layers = preset.bass_osc if self.bass else preset.osc
        self.phases = rng.random(len(layers))
        self.stage = "A"
        self.level = 0.0
        self.rel_rate = 0.0
        self.rel_tau = 0.0  # >0: exponential "drag" release (samples)
        self.gen = 0  # which chord press this voice belongs to
        self.choked = False
        self.off_t = 0.0  # clock time of the last note_off

    def set_key(self, key):
        self.key = key
        self.note = key - ACCENT_FLAG if key >= ACCENT_FLAG else key - BASS_FLAG if key >= BASS_FLAG else key
        self.ftgt = 440.0 * 2 ** ((self.note - 69) / 12)


class Synth:
    MAX_VOICES = 14
    GLIDE_RANGE = 7.5  # semitones: how far a released voice may be borrowed for a glide

    def __init__(self, samplerate: int = 48000, blocksize: int = 512):
        self.sr = samplerate
        self.blocksize = blocksize
        self.volume = 0.7  # 0.0 - 1.0
        self.preset_idx = 0
        self.preset = PRESETS[0]
        self._voices = {}
        self._rng = np.random.default_rng(7)
        self._lock = threading.Lock()
        self._stream = None
        self._lfo_phase = 0.0
        self._zi = np.zeros(2)
        self._clock = time.perf_counter  # seconds; tests can replace it with a simulated clock
        self._zi_split = np.zeros(2)
        self._split_key = None
        self._split = None
        self._coef_key = None
        self._zi_hp = np.zeros(2)
        self._hp_key = None
        self._hp = (np.array([1.0, 0, 0]), np.array([1.0, 0, 0]))
        self._coef = (np.array([1.0, 0, 0]), np.array([1.0, 0, 0]))
        self._chorus = _Chorus(samplerate)
        self._echo = _Echo(samplerate)
        self._reverb = _Reverb(samplerate)
        self._click_len = int(0.025 * samplerate)
        self._click_pos = self._click_len  # idle
        self._click_freq = 1400.0
        self._now = 0  # samples rendered so far (the synth's own clock, so offline renders behave like live ones)
        self._last_on = -10 ** 9
        self._gen = 0

    @property
    def preset_name(self):
        return self.preset.name

    # ---- presets -------------------------------------------------------
    def set_preset(self, idx: int):
        with self._lock:
            self.preset_idx = idx % len(PRESETS)
            self.preset = PRESETS[self.preset_idx]
            self._voices.clear()  # old voices have the old oscillator layout

    def next_preset(self):
        self.set_preset(self.preset_idx + 1)

    def extra_notes(self, notes):
        """Notes to add to a chord for this preset: a bass voice one octave under the lowest note."""
        if self.preset.bass_osc and notes:
            return (BASS_FLAG + min(notes) - 12,)
        return ()

    # ---- audio device --------------------------------------------------
    def start(self):
        import sounddevice as sd

        self._stream = sd.OutputStream(
            samplerate=self.sr, channels=2, blocksize=self.blocksize,
            dtype="float32", latency="low", callback=self._callback,
        )
        self._stream.start()

    def stop(self):
        if self._stream:
            for close in (self._stream.abort, self._stream.close):  # abort = don't wait for audio to drain
                try:
                    close()
                except Exception:
                    pass
            self._stream = None

    def _callback(self, outdata, frames, time_info, status):
        outdata[:] = self.render(frames)

    def click(self, accent: bool = False):
        """Metronome tick, used by the looper while you record."""
        self._click_freq = 2000.0 if accent else 1400.0
        self._click_pos = 0

    # ---- note control --------------------------------------------------
    def note_on(self, key: int):
        with self._lock:
            if self._now - self._last_on > 0.03 * self.sr:  # notes >30 ms apart start a new chord press
                self._gen += 1
            self._last_on = self._now
            v = self._voices.get(key)
            if v:  # retrigger from wherever the envelope is
                if v.stage == "R":  # it was released a moment ago: apply the fade it has had since (a block is longer than a fast re-strike gap)
                    gap = max(self._clock() - v.off_t, 0.0) * self.sr
                    if v.rel_tau > 0:
                        v.level *= float(np.exp(-gap / v.rel_tau))
                    else:
                        v.level = max(v.level - gap * v.rel_rate, 0.0)
                v.stage, v.gen, v.rel_tau, v.choked = "A", self._gen, 0.0, False
                return
            is_accent = key >= ACCENT_FLAG
            is_bass = BASS_FLAG <= key < ACCENT_FLAG
            if self.preset.glide > 0 and not is_accent:
                note = key - BASS_FLAG if is_bass else key
                new_f = 440.0 * 2 ** ((note - 69) / 12)
                best, best_d = None, self.GLIDE_RANGE
                for u in self._voices.values():
                    if u.stage == "R" and u.bass == is_bass and u.level > 0.03:
                        d = abs(12 * np.log2(u.fcur / new_f))
                        if d < best_d:
                            best, best_d = u, d
                if best is not None:  # reuse a fading voice: it slides from its pitch to the new note
                    del self._voices[best.key]
                    best.set_key(key)
                    best.stage, best.gen, best.rel_tau, best.choked = "A", self._gen, 0.0, False
                    self._voices[key] = best
                    return
            if len(self._voices) >= self.MAX_VOICES:
                self._voices.pop(next(iter(self._voices)))
            nv = _Voice(key, self.preset, self._rng)
            nv.gen = self._gen
            if is_accent and (base := self._voices.get(key - ACCENT_FLAG)) is not None:
                nv.phases = base.phases.copy()  # phase-locked to the chord's own voice, so the two add up (+6 dB)
            self._voices[key] = nv

    def note_off(self, key: int):
        with self._lock:
            v = self._voices.get(key)
            if v and v.stage != "R":
                v.stage = "R"
                v.off_t = self._clock()
                if self.preset.drag > 0:
                    v.rel_tau = self.preset.drag * self.sr / np.log(10.0)  # -20 dB after `drag` seconds
                else:
                    v.rel_rate = max(v.level, 1e-3) / max(self.preset.release * self.sr, 1.0)

    def all_off(self):
        for n in list(self._voices):
            self.note_off(n)

    # ---- envelope ------------------------------------------------------
    def _env(self, v: _Voice, F: int) -> np.ndarray:
        p, sr = self.preset, self.sr
        a_r = 1.0 / max(p.attack * sr, 1.0)
        d_r = (1.0 - p.sustain) / max(p.decay * sr, 1.0)
        out = np.zeros(F)
        i, lvl = 0, v.level
        while i < F:
            if v.stage == "A":
                n = min(F - i, int(np.ceil((1.0 - lvl) / a_r)))
                if n <= 0:
                    v.stage = "D"
                    continue
                out[i:i + n] = lvl + a_r * np.arange(1, n + 1)
                lvl, i = out[i + n - 1], i + n
                if lvl >= 1.0 - 1e-9:
                    lvl, v.stage = 1.0, "D"
            elif v.stage == "D":
                if d_r <= 0 or lvl <= p.sustain:
                    v.stage = "S"
                    continue
                n = min(F - i, int(np.ceil((lvl - p.sustain) / d_r)))
                out[i:i + n] = np.maximum(lvl - d_r * np.arange(1, n + 1), p.sustain)
                lvl, i = out[i + n - 1], i + n
                if lvl <= p.sustain + 1e-9:
                    lvl, v.stage = p.sustain, "S"
            elif v.stage == "S":
                out[i:] = lvl
                i = F
            elif v.stage == "R" and v.rel_tau > 0:  # ringing chord: slow exponential fade
                seg = lvl * np.exp(-np.arange(1, F - i + 1) / v.rel_tau)
                out[i:] = seg
                lvl, i = float(seg[-1]), F
                if lvl < 1e-3:
                    lvl, v.stage = 0.0, "X"
            elif v.stage == "R":
                n = min(F - i, int(np.ceil(lvl / v.rel_rate)))
                if n > 0:
                    out[i:i + n] = np.maximum(lvl - v.rel_rate * np.arange(1, n + 1), 0.0)
                    lvl = out[i + n - 1]
                i += n
                if lvl <= 1e-9 or n <= 0:
                    lvl, v.stage, i = 0.0, "X", F
            else:
                i = F
        v.level = float(lvl)
        return out

    # ---- filters -------------------------------------------------------
    def _lowpass(self, fc: float, q: float):
        key = (round(fc, 1), round(q, 3))
        if key != self._coef_key:
            fc = min(max(fc, 40.0), 0.45 * self.sr)
            w0 = 2 * np.pi * fc / self.sr
            cw, alpha = np.cos(w0), np.sin(w0) / (2 * q)
            b = np.array([(1 - cw) / 2, 1 - cw, (1 - cw) / 2])
            a = np.array([1 + alpha, -2 * cw, 1 - alpha])
            self._coef, self._coef_key = (b / a[0], a / a[0]), key
        return self._coef

    # ---- render --------------------------------------------------------
    def _mix(self, voices, layers, F, t, mono):
        """Add one group of voices (all sharing the same oscillator layout) into `mono`."""
        p = self.preset
        env = np.stack([self._env(v, F) for v in voices])
        P = np.stack([v.phases for v in voices])
        cur = np.array([v.fcur for v in voices])[:, None]
        tgt = np.array([v.ftgt for v in voices])[:, None]
        gliding = p.glide > 0 and bool(np.any(cur != tgt))
        if gliding:  # exponential slide from the old pitch to the new one
            fvec = tgt + (cur - tgt) * np.exp(-t / (p.glide * self.sr))
        else:
            fvec = tgt
        newP = np.empty_like(P)
        for u, (kind, gain, cents) in enumerate(layers):
            inc = fvec * (2.0 ** (cents / 1200.0)) / self.sr
            if gliding:
                ph = (P[:, u:u + 1] + np.cumsum(inc, axis=1)) % 1.0
            else:
                ph = (P[:, u:u + 1] + inc * t) % 1.0
            newP[:, u] = ph[:, -1]
            sig = _wave(kind, ph, inc, env, p) * env * gain
            if not voices[0].bass and (p.tilt_db_oct or p.accent_gain != 1.0):
                sig = sig * np.array([10.0 ** (-(v.note - 60) / 12.0 * p.tilt_db_oct / 20.0) * (p.accent_gain if v.accent else 1.0) for v in voices])[:, None]
            mono += sig.sum(axis=0)
        for i, v in enumerate(voices):
            v.phases = newP[i]
            v.fcur = float(fvec[i, -1]) if gliding else v.ftgt

    def render(self, F: int) -> np.ndarray:
        p = self.preset
        mono = np.zeros(F)
        bassbuf = np.zeros(F) if p.stereo else None  # stereo sounds keep the bass apart so it can sit on the other side
        with self._lock:
            self._now += F
            voices = list(self._voices.values())
            if p.drag > 0:  # the next chord press ends whatever is still ringing from before
                for v in voices:
                    if v.stage == "R" and v.gen < self._gen and not v.choked:
                        v.choked, v.rel_tau = True, 0.0
                        v.rel_rate = max(v.level, 1e-3) / max(p.choke * self.sr, 1.0)
            if voices:
                t = np.arange(1, F + 1)
                chord_v = [v for v in voices if not v.bass]
                bass_v = [v for v in voices if v.bass]
                if chord_v:
                    self._mix(chord_v, p.osc, F, t, mono)
                if bass_v:
                    self._mix(bass_v, p.bass_osc, F, t, bassbuf if p.stereo else mono)
                for v in voices:
                    if v.stage == "X":
                        self._voices.pop(v.key, None)

        norm = 0.30 / np.sqrt(sum(g for _, g, _ in p.osc))
        mono *= norm
        if bassbuf is not None:
            bassbuf *= norm

        # LFO: tremolo + filter sweep
        n = np.arange(F)
        lfo = np.sin(2 * np.pi * (self._lfo_phase + p.lfo_rate * (n + 1) / self.sr))
        if p.trem_depth:
            mono *= 1.0 - p.trem_depth * (0.5 + 0.5 * lfo)
        lfo_mid = lfo[F // 2]
        self._lfo_phase = (self._lfo_phase + p.lfo_rate * F / self.sr) % 1.0

        b, a = self._lowpass(p.cutoff * 2.0 ** (p.filt_lfo * lfo_mid), p.resonance)
        mono, self._zi = lfilter(b, a, mono, zi=self._zi)

        if p.lowcut:
            if self._hp_key != p.lowcut:
                w0 = 2 * np.pi * p.lowcut / self.sr
                cw, alpha = np.cos(w0), np.sin(w0) / (2 * 0.707)
                hb = np.array([(1 + cw) / 2, -(1 + cw), (1 + cw) / 2])
                ha = np.array([1 + alpha, -2 * cw, 1 - alpha])
                self._hp, self._hp_key = (hb / ha[0], ha / ha[0]), p.lowcut
            mono, self._zi_hp = lfilter(self._hp[0], self._hp[1], mono, zi=self._zi_hp)

        if bassbuf is not None:  # two-band pan of the chord, bass on its own side
            if self._split_key != p.pan_split:
                self._split, self._split_key = ss_butter(p.pan_split, self.sr), p.pan_split
            lo, self._zi_split = lfilter(self._split[0], self._split[1], mono, zi=self._zi_split)
            hi = mono - lo
            (ll, lr), (hl, hr), (bl, br) = lr_gains(p.pan_lo_db), lr_gains(p.pan_hi_db), lr_gains(p.bass_pan_db)
            l = lo * ll + hi * hl + bassbuf * bl
            r = lo * lr + hi * hr + bassbuf * br
        else:
            l, r = self._chorus.process(mono, p.chorus)
        if p.delay_mix:
            l, r = self._echo.process(l, r, p.delay_mix, p.delay_time, p.delay_fb)
        if p.reverb_mix:
            l, r = self._reverb.process(l, r, p.reverb_mix, p.reverb_size)

        if self._click_pos < self._click_len:
            m = min(F, self._click_len - self._click_pos)
            tt = (self._click_pos + np.arange(m)) / self.sr
            tick = np.sin(2 * np.pi * self._click_freq * tt) * np.exp(-tt * 180.0) * 0.5
            l, r = l.copy(), r.copy()
            l[:m] += tick
            r[:m] += tick
            self._click_pos += m

        out = np.tanh(np.stack([l, r], axis=1) * self.volume * 1.5 * p.trim)
        return out.astype(np.float32)
