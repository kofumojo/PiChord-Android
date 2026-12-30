"""PiChord performance engine: transport clock, note bus, play modes and a looper.

Everything here is independent of pygame and of the audio library, so it can be tested
with a fake synth (see test_engine.py).

Threads: the Transport runs one background thread (~1 ms tick). The UI thread calls
PlayEngine.press/release and Looper.press. Lock order is always
engine -> bus -> synth, and looper -> bus -> synth, and bus listeners run after the
bus lock is released, so these cannot deadlock.
"""
import bisect
import heapq
import itertools
import math
import threading
import time
import traceback
from typing import Callable, Dict, List, Set

from chords import ACCENT_FLAG, BASS_FLAG

LIVE = "live"


# --------------------------------------------------------------------------- clock
class Transport:
    """Beat clock. `beat` advances continuously at `bpm`; callbacks get (prev_beat, now_beat)."""

    def __init__(self, bpm: float = 100.0):
        self.bpm = bpm
        self.beat = 0.0
        self._callbacks: List[Callable[[float, float], None]] = []
        self._running = False
        self._thread = None

    def add(self, fn):
        self._callbacks.append(fn)

    def advance(self, beats: float):
        """Move the clock by hand (used by tests and by the thread)."""
        prev = self.beat
        self.beat += beats
        for fn in self._callbacks:
            try:
                fn(prev, self.beat)
            except Exception:
                traceback.print_exc()

    def start(self):
        self._running = True
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self):
        self._running = False

    def _run(self):
        last = time.perf_counter()
        while self._running:
            time.sleep(0.001)
            now = time.perf_counter()
            self.advance((now - last) * self.bpm / 60.0)
            last = now


# --------------------------------------------------------------------------- note bus
class NoteBus:
    """Sits between everything that makes notes and the synth. A note sounds while at least one
    source (live playing, loop layer 0, loop layer 1, ...) holds it, so a loop ending never
    cuts off a note you are still holding."""

    def __init__(self, synth):
        self.synth = synth
        self._active: Dict[int, Set[str]] = {}
        self._lock = threading.Lock()
        self.listeners: List[Callable[[str, int, bool], None]] = []

    def on(self, src: str, note: int):
        with self._lock:
            sources = self._active.setdefault(note, set())
            fresh = not sources or src in sources  # first holder, or the same holder retriggering
            sources.add(src)
        if fresh:
            self.synth.note_on(note)
        for fn in self.listeners:
            fn(src, note, True)

    def off(self, src: str, note: int):
        with self._lock:
            sources = self._active.get(note)
            if not sources or src not in sources:
                return
            sources.discard(src)
            last = not sources
            if last:
                del self._active[note]
        if last:
            self.synth.note_off(note)
        for fn in self.listeners:
            fn(src, note, False)

    def holds(self, src: str, note: int) -> bool:
        with self._lock:
            return src in self._active.get(note, ())

    def release_src(self, src: str):
        with self._lock:
            notes = [n for n, s in self._active.items() if src in s]
        for n in notes:
            self.off(src, n)


# --------------------------------------------------------------------------- play modes
MODES = ["Chord Play", "Chord Sustain", "Chord Repeat", "Arpeggio", "Waterfall"]


class _Held:
    __slots__ = ("all", "notes", "bass", "alive", "step", "arp", "key", "cyc")

    def __init__(self, notes):
        self.bass = tuple(n for n in notes if n >= BASS_FLAG)
        self.notes = tuple(n for n in notes if n < BASS_FLAG)
        self.all = self.bass + self.notes  # bass first
        self.alive = True
        self.step = 0
        self.key = 0  # which chord key holds this chord
        self.cyc = 0  # position in the hold-cycle
        base = sorted(self.notes) + [n + 12 for n in sorted(self.notes)]
        self.arp = base + base[-2:0:-1]  # up two octaves-ish, then back down


class PlayEngine:
    REPEAT_RATE = 0.5  # beats per step (1/8 notes)
    ARP_RATE = 0.25  # beats per step (1/16 notes)
    GATE = 0.6  # note length as a fraction of a step
    WATERFALL_STEP = 0.125  # beats between notes in a waterfall
    # hold-cycle: keep a key held and it walks on through related chords, one change per bar
    CYCLE_OFFSETS = (0, 2, 4, 5, 6)  # scale degrees above the pressed one (measured from the clip: IV vi I ii iii)
    CYCLE_BARS = (2, 1, 1, 2, 2)  # bars each chord lasts
    BEATS_PER_BAR = 4.0
    on_cycle = None  # optional callback(degree) when the hold-cycle moves to a new chord
    accent_on = False  # Chord Repeat: each step also accents one of the chord's upper notes, stepping upward
    ACCENT_FROM = 2  # accents walk through the chord's notes from this index up (the low pair and the bass stay even)
    cycle_fn = None  # callable(degree) -> notes; set by the app to switch hold-cycling on (None = off)
    gate_override = 0.0  # >0: the current sound's own gate (set by the app when the sound changes)

    def __init__(self, bus: NoteBus, transport: Transport):
        self.bus = bus
        self.tr = transport
        self.mode_idx = 0
        self._held: Dict[int, _Held] = {}
        self._sustained: tuple = ()
        self._heap = []
        self._seq = itertools.count()
        self._lock = threading.RLock()
        transport.add(self._tick)

    @property
    def mode(self) -> str:
        return MODES[self.mode_idx]

    def next_mode(self):
        self.release_all()
        self.mode_idx = (self.mode_idx + 1) % len(MODES)

    # ---- scheduling ----
    def _at(self, beat, fn):
        heapq.heappush(self._heap, (beat, next(self._seq), fn))

    def _tick(self, prev, now):
        with self._lock:
            while self._heap and self._heap[0][0] <= now:
                beat, _, fn = heapq.heappop(self._heap)
                fn(beat)

    @staticmethod
    def _next_grid(b: float, step: float) -> float:
        t = (math.floor(b / step) + 1) * step
        return t if t - b > 0.1 * step else t + step

    def _held_elsewhere(self, note, exclude: _Held) -> bool:
        return any(h is not exclude and note in h.all for h in self._held.values())

    # ---- input ----
    def press(self, degree: int, notes):
        with self._lock:
            self._stop(degree)
            h = _Held(notes)
            h.key = degree
            self._held[degree] = h
            self._start(h)
            if self.cycle_fn:
                self._schedule_cycle(h, self.tr.beat)

    def _schedule_cycle(self, h: _Held, b: float):
        self._at(b + self.CYCLE_BARS[h.cyc % len(self.CYCLE_BARS)] * self.BEATS_PER_BAR, lambda b2: self._cycle(h, b2))

    def _cycle(self, h: _Held, b: float):
        if not h.alive or not self.cycle_fn:
            return
        cyc = (h.cyc + 1) % len(self.CYCLE_OFFSETS)
        deg = (h.key + self.CYCLE_OFFSETS[cyc]) % 7
        nh = _Held(self.cycle_fn(deg))
        nh.key, nh.cyc, nh.step = h.key, cyc, h.step  # the accent walk carries on across chord changes
        self._stop(h.key)
        self._held[h.key] = nh
        self._start(nh)
        self._schedule_cycle(nh, b)
        if self.on_cycle:
            self.on_cycle(deg)

    def _start(self, h: _Held):
        if True:
            m = self.mode
            if m == "Chord Sustain":
                self._release_sustained()
            if m in ("Chord Play", "Chord Sustain"):
                for n in h.all:
                    self.bus.on(LIVE, n)
                if m == "Chord Sustain":
                    self._sustained = h.all
            elif m == "Chord Repeat":
                self._repeat_step(h, self.tr.beat)
            elif m == "Arpeggio":
                for n in h.bass:  # the bass note holds underneath the arpeggio
                    self.bus.on(LIVE, n)
                self._arp_step(h, self.tr.beat)
            elif m == "Waterfall":
                self._waterfall(h)

    def release(self, degree: int):
        with self._lock:
            self._stop(degree)

    def _stop(self, degree: int):
        h = self._held.pop(degree, None)
        if not h:
            return
        h.alive = False
        if self.mode in ("Chord Play", "Waterfall"):
            for n in h.all:
                if not self._held_elsewhere(n, h):
                    self.bus.off(LIVE, n)
        elif self.mode == "Arpeggio":
            for n in h.bass:
                self.bus.off(LIVE, n)
        # Chord Sustain keeps sounding; Repeat/Arp finish their current gate on their own

    def _release_sustained(self):
        for n in self._sustained:
            self.bus.off(LIVE, n)
        self._sustained = ()

    def release_all(self):
        with self._lock:
            for d in list(self._held):
                self._stop(d)
            self._release_sustained()
            self.bus.release_src(LIVE)

    # ---- modes ----
    def _repeat_step(self, h: _Held, b: float):
        if not h.alive:
            return
        ns = list(h.all)
        acc = self._accent_note(h)
        if acc is not None:
            ns.append(ACCENT_FLAG + acc)
        for n in ns:
            self.bus.on(LIVE, n)
        self._at(b + (self.gate_override or self.GATE) * self.REPEAT_RATE, lambda _b: [self.bus.off(LIVE, n) for n in ns if not self._held_elsewhere(n, h)])
        self._at(self._next_grid(b, self.REPEAT_RATE), lambda b2: self._repeat_step(h, b2))

    def _accent_note(self, h: _Held):
        if not self.accent_on or not h.notes:
            return None
        pool = sorted(h.notes)
        pool = pool[self.ACCENT_FROM:] if len(pool) > self.ACCENT_FROM + 1 else pool
        n = pool[h.step % len(pool)]
        h.step += 1
        return n

    def _arp_step(self, h: _Held, b: float):
        if not h.alive:
            return
        n = h.arp[h.step % len(h.arp)]
        h.step += 1
        self.bus.on(LIVE, n)
        self._at(b + (self.gate_override or self.GATE) * self.ARP_RATE, lambda _b, n=n: self.bus.off(LIVE, n))
        self._at(self._next_grid(b, self.ARP_RATE), lambda b2: self._arp_step(h, b2))

    def _waterfall(self, h: _Held):
        now = self.tr.beat
        for i, n in enumerate(h.bass + tuple(sorted(h.notes))):
            if i == 0:
                self.bus.on(LIVE, n)
            else:
                self._at(now + i * self.WATERFALL_STEP, lambda _b, n=n: self.bus.on(LIVE, n) if h.alive else None)


# --------------------------------------------------------------------------- looper
class Looper:
    """Records what you play (as note events, so arps and waterfalls loop too) over a fixed
    number of bars and layers further passes on top.

    Loop button: idle -> armed (starts on your first note) -> REC for one pass -> PLAY.
    In PLAY the button arms an overdub that starts at the next loop boundary and runs one pass.
    Pressing while armed or recording cancels that pass.
    """
    BAR_CHOICES = (1, 2, 4)

    def __init__(self, bus: NoteBus, transport: Transport, click: Callable[[bool], None] = None):
        self.bus = bus
        self.tr = transport
        self.click = click
        self.bars = 2
        self.state = "idle"  # idle armed rec play armed_od overdub
        self.anchor = 0.0
        self._pass_start = 0.0
        self._cur: List[tuple] = []
        self._open: Set[int] = set()
        self.layers: List[tuple] = []  # each: (sorted times, events)
        self._lock = threading.RLock()
        bus.listeners.append(self._on_bus)
        transport.add(self._tick)

    @property
    def length(self) -> float:
        return self.bars * 4.0

    # ---- buttons ----
    def press(self):
        with self._lock:
            s = self.state
            if s == "idle":
                self._begin_pass("armed")
            elif s == "play":
                self._begin_pass("armed_od")
            elif s in ("armed", "rec"):
                self._cur, self._open, self.state = [], set(), "idle"
            elif s in ("armed_od", "overdub"):
                self._cur, self._open, self.state = [], set(), "play"

    def _begin_pass(self, state):
        self._cur, self._open, self.state = [], set(), state

    def undo(self):
        with self._lock:
            if self.state in ("armed", "rec", "armed_od", "overdub"):
                self.press()  # cancel the pass in progress
                return
            if self.layers:
                self.layers.pop()
                self.bus.release_src(f"loop{len(self.layers)}")
                if not self.layers:
                    self.state = "idle"

    def clear(self):
        with self._lock:
            for i in range(len(self.layers)):
                self.bus.release_src(f"loop{i}")
            self.layers, self._cur, self._open, self.state = [], [], set(), "idle"

    def cycle_bars(self):
        with self._lock:
            if self.state == "idle" and not self.layers:
                i = self.BAR_CHOICES.index(self.bars)
                self.bars = self.BAR_CHOICES[(i + 1) % len(self.BAR_CHOICES)]

    # ---- recording ----
    def _on_bus(self, src, note, on):
        if src != LIVE:
            return
        with self._lock:
            b = self.tr.beat
            if self.state == "armed" and on:
                self.anchor = self._pass_start = math.floor(b)
                self.state = "rec"
            if self.state not in ("rec", "overdub"):
                return
            rel = b - self._pass_start
            if not 0 <= rel < self.length:
                return
            if on:
                self._open.add(note)
                self._cur.append((rel, note, True))
            elif note in self._open:  # ignore releases of notes held from before the pass
                self._open.discard(note)
                self._cur.append((rel, note, False))

    def _commit(self):
        for n in list(self._open):
            self._cur.append((self.length - 0.001, n, False))
        events = sorted(self._cur, key=lambda e: e[0])
        if events:
            self.layers.append(([e[0] for e in events], events))
        self._cur, self._open = [], set()
        self.state = "play" if self.layers else "idle"

    # ---- clock ----
    def _tick(self, prev, now):
        with self._lock:
            s, L = self.state, self.length
            if self.click and s != "idle" and s != "play" and math.floor(now) > math.floor(prev):
                self.click(s != "armed" and (math.floor(now) - math.floor(self.anchor)) % 4 == 0)

            p0, p1 = (prev - self.anchor) % L, (now - self.anchor) % L
            wrapped = p1 < p0

            if s == "armed_od" and wrapped:
                self._pass_start = now - p1
                self.state = s = "overdub"
            elif s == "rec" and now - self._pass_start >= L:
                self._commit()
                s, p0, wrapped = self.state, p1, False  # start playback from here
            elif s == "overdub" and wrapped:
                self._commit()
                s = self.state

            if self.layers and s in ("play", "armed_od", "overdub"):
                self._play(p0, p1, wrapped, L)

    def _play(self, p0, p1, wrapped, L):
        spans = [(p0, L + 1.0), (-1.0, p1)] if wrapped else [(p0, p1)]
        for idx, (times, events) in enumerate(self.layers):
            src = f"loop{idx}"
            for a, b in spans:
                for t, note, on in events[bisect.bisect_right(times, a):bisect.bisect_right(times, b)]:
                    if on:
                        self.bus.on(src, note)
                    else:
                        self.bus.off(src, note)

    # ---- for the UI ----
    def progress(self) -> float:
        if self.state in ("idle", "armed", "armed_od") and not self.layers:
            return 0.0
        return ((self.tr.beat - self.anchor) % self.length) / self.length
