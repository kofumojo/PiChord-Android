"""PiChord: 7 chord buttons + touchscreen modifiers, play modes and a looper.

Keyboard (stand-in for the real buttons while you wire things up):
  A S D F G H J   chord buttons 1-7
  Arrow keys      momentary modifiers for testing: Up 7th, Down sus4, Left sus2, Right add9
  ESC             quit
Touchscreen:
  7th / sus2 / sus4 / add9  latch on or off (applied to the next chord you play)
  Mode   cycles Chord Play, Chord Sustain, Chord Repeat, Arpeggio, Waterfall
  BPM    sets the tempo for repeat, arpeggio, waterfall and the looper
  Loop   records one pass of what you play, then loops it. Tap again for an overdub layer.
  Undo / Clear / Bars  manage the loop
Run:  python3 main.py              (windowed 320x480)
      python3 main.py --fullscreen
      python3 main.py --gpio       (also read the 7 physical buttons)
      python3 main.py --pads       (also show on-screen chord pads for testing)
      python3 main.py --fullscreen --rotate 270   (landscape screen mounted upright and the UI is upside down)
"""
import argparse
import os
import threading

os.environ.setdefault("SDL_VIDEO_CENTERED", "1")  # windowed mode opens in the middle of the screen

import pygame

from chords import NOTE_NAMES, SCALE_NAMES, Modifiers, build_chord
from engine import Looper, NoteBus, PlayEngine, Transport
from synth import Synth
from viewport import make_view, to_logical

# BCM GPIO numbers for chord buttons 1-7 (header pins 29, 31, 32, 33, 36, 37, 38).
# Each button connects its GPIO to GND; the Pi's internal pull-ups do the rest.
CHORD_PINS = [5, 6, 12, 13, 16, 26, 20]
GPIO_DOWN = pygame.USEREVENT + 1
GPIO_UP = pygame.USEREVENT + 2


def setup_gpio():
    """Hook the 7 physical buttons up to the app. gpiozero calls back on its own thread,
    so we post pygame events instead of touching app state directly."""
    from gpiozero import Button

    buttons = []
    for degree, pin in enumerate(CHORD_PINS):
        b = Button(pin, pull_up=True, bounce_time=0.01)
        b.when_pressed = lambda d=degree: pygame.event.post(pygame.event.Event(GPIO_DOWN, degree=d))
        b.when_released = lambda d=degree: pygame.event.post(pygame.event.Event(GPIO_UP, degree=d))
        buttons.append(b)
    return buttons


CHORD_KEYS = [pygame.K_a, pygame.K_s, pygame.K_d, pygame.K_f, pygame.K_g, pygame.K_h, pygame.K_j]

# Greyish-blue theme
BG = (50, 62, 80)
PANEL = (72, 87, 110)
PAD = (94, 112, 138)
PAD_ON = (244, 196, 110)
TEXT = (236, 241, 248)
DIM = (164, 178, 198)
REC = (235, 95, 95)
PLAY = (120, 214, 150)

LOOP_LABEL = {
    "idle": ("Loop off", DIM),
    "armed": ("Play a chord to start", REC),
    "rec": ("RECORDING", REC),
    "play": ("LOOPING", PLAY),
    "armed_od": ("Overdub next bar", PAD_ON),
    "overdub": ("OVERDUB", PAD_ON),
}


class App:
    def __init__(self, synth, engine, looper, transport, size, fullscreen, pads=False, rotate="auto", zoom=1.0):
        pygame.init()
        cw, ch = size
        if fullscreen:
            self.display = pygame.display.set_mode((0, 0), pygame.FULLSCREEN)  # whatever the screen really is
            pygame.mouse.set_visible(False)
        else:
            self.display = pygame.display.set_mode((int(cw * zoom), int(ch * zoom)))
        pygame.display.set_caption("PiChord")
        # The UI is drawn on a fixed portrait canvas, then centred, scaled and (if the screen is landscape)
        # rotated onto the real display. Touches are mapped back the other way.
        dw, dh = self.display.get_size()
        rot = (90 if dw > dh and ch > cw else 0) if rotate == "auto" else int(rotate)
        self.view = make_view(cw, ch, dw, dh, rot)
        v = self.view
        self.direct = rot == 0 and v["scale"] == 1.0 and v["ox"] == 0 and v["oy"] == 0
        self.canvas = self.display if self.direct else pygame.Surface((cw, ch))
        self.screen = self.canvas  # everything below draws onto the portrait canvas
        self.W, self.H = cw, ch
        print(f"PiChord: display {dw}x{dh}, UI {cw}x{ch}, rotate {rot}, scale {v['scale']:.2f}")
        self.synth, self.engine, self.looper, self.tr = synth, engine, looper, transport
        self.show_pads = pads  # on-screen chord pads, only for testing without the real buttons

        self.key = 0
        self.scale_idx = 0
        self.mod_seventh = False
        self.mod_sus = None  # None, 'sus2' or 'sus4'
        self.mod_add9 = False
        self.held = {}  # degree -> midi notes (for highlighting pads)
        self.last_chord = None
        self.touch_degree = None

        s = self.H / 480
        self.f_big = pygame.font.Font(None, int(88 * s))
        self.f_mid = pygame.font.Font(None, int(34 * s))
        self.f_small = pygame.font.Font(None, int(24 * s))
        self._layout()

    # ---- layout -------------------------------------------------------
    def _layout(self):
        W, H, m = self.W, self.H, 6
        self.exit_rect = pygame.Rect(m, m, 50, 26)  # small Exit button, top left
        bh = int(H * 0.07)
        y0 = int(H * 0.41)
        rows = [
            [("Key -", self.key_down), ("Key +", self.key_up), ("Scale", self.next_scale)],
            [("Sound", self.next_preset), ("Vol -", self.vol_down), ("Vol +", self.vol_up)],
            [("Mode", self.next_mode), ("BPM -", self.bpm_down), ("BPM +", self.bpm_up)],
            [("Loop", self.looper.press), ("Undo", self.looper.undo), ("Clear", self.looper.clear), ("Bars", self.looper.cycle_bars)],
        ]
        self.buttons = []
        for r, row in enumerate(rows):
            n = len(row)
            bw = (W - (n + 1) * m) // n
            for c, (label, action) in enumerate(row):
                rect = pygame.Rect(m + c * (bw + m), y0 + r * (bh + m), bw, bh)
                self.buttons.append((rect, label, action))

        top = y0 + len(rows) * (bh + m) + m
        avail = H - top - m
        mh = int(avail * 0.58) if self.show_pads else avail
        cw, ch = (W - 3 * m) // 2, (mh - m) // 2
        labels = [("7th", "seventh"), ("sus2", "sus2"), ("sus4", "sus4"), ("add9", "add9")]
        self.mod_buttons = [
            (pygame.Rect(m + (i % 2) * (cw + m), top + (i // 2) * (ch + m), cw, ch), lab, key)
            for i, (lab, key) in enumerate(labels)
        ]
        if self.show_pads:
            ptop = top + mh + m
            pw = (W - 8 * m) // 7
            self.pads = [pygame.Rect(m + i * (pw + m), ptop, pw, H - ptop - m) for i in range(7)]
        else:
            self.pads = []

    # ---- state changes ------------------------------------------------
    def _release_all(self):
        self.held.clear()
        self.engine.release_all()

    def key_up(self):
        self._release_all()
        self.key = (self.key + 1) % 12

    def key_down(self):
        self._release_all()
        self.key = (self.key - 1) % 12

    def next_scale(self):
        self._release_all()
        self.scale_idx = (self.scale_idx + 1) % len(SCALE_NAMES)

    def next_preset(self):
        self._release_all()
        self.synth.next_preset()
        self._apply_preset_behaviour()

    def next_mode(self):
        self.held.clear()
        self.engine.next_mode()

    def bpm_up(self):
        self.tr.bpm = min(200.0, self.tr.bpm + 5)

    def bpm_down(self):
        self.tr.bpm = max(50.0, self.tr.bpm - 5)

    def vol_up(self):
        self.synth.volume = min(1.0, round(self.synth.volume + 0.1, 2))

    def vol_down(self):
        self.synth.volume = max(0.0, round(self.synth.volume - 0.1, 2))

    def toggle_mod(self, key: str):
        """Touch toggles latch (the touch panel is single-touch, so holding two isn't possible)."""
        if key == "seventh":
            self.mod_seventh = not self.mod_seventh
        elif key == "add9":
            self.mod_add9 = not self.mod_add9
        else:  # sus2 / sus4 are mutually exclusive
            self.mod_sus = None if self.mod_sus == key else key

    def current_mods(self) -> Modifiers:
        k = pygame.key.get_pressed()  # arrow keys still work as a momentary joystick for testing
        sus = "sus4" if k[pygame.K_DOWN] else "sus2" if k[pygame.K_LEFT] else self.mod_sus
        return Modifiers(seventh=self.mod_seventh or k[pygame.K_UP], sus=sus, add9=self.mod_add9 or k[pygame.K_RIGHT])

    def mod_active(self, key: str) -> bool:
        return {"seventh": self.mod_seventh, "add9": self.mod_add9}.get(key, self.mod_sus == key)

    def press(self, degree: int):
        if degree in self.held:
            return
        notes = self._chord_notes(degree)
        self.held[degree] = notes
        self.engine.press(degree, notes)

    def _chord_notes(self, degree: int):
        """Notes for a chord key, plus the sound's bass voice. Also used when a held key cycles on to its next chord."""
        chord = build_chord(self.key, SCALE_NAMES[self.scale_idx], degree, self.current_mods(), lush=self.synth.preset.lush)
        self.last_chord = chord
        return chord.notes + self.synth.extra_notes(chord.notes)

    def _apply_preset_behaviour(self):
        p = self.synth.preset
        self.engine.gate_override = p.gate  # e.g. PiChord Wavey re-strikes almost legato
        self.engine.cycle_fn = self._chord_notes if p.cycle else None  # holding a key walks through related chords
        self.engine.accent_on = p.pattern  # Chord Repeat accents a different chord note on every step

    def release(self, degree: int):
        self.held.pop(degree, None)
        self.engine.release(degree)

    # ---- events -------------------------------------------------------
    def handle(self, e) -> bool:
        if e.type == pygame.QUIT or (e.type == pygame.KEYDOWN and e.key == pygame.K_ESCAPE):
            return False
        if e.type == pygame.KEYDOWN and e.key in CHORD_KEYS:
            self.press(CHORD_KEYS.index(e.key))
        elif e.type == pygame.KEYUP and e.key in CHORD_KEYS:
            self.release(CHORD_KEYS.index(e.key))
        elif e.type == GPIO_DOWN:
            self.press(e.degree)
        elif e.type == GPIO_UP:
            self.release(e.degree)
        elif e.type == pygame.MOUSEBUTTONDOWN:
            pos = self._to_logical(e.pos)
            if self.exit_rect.collidepoint(pos):
                return False  # quit the app
            for rect, _, action in self.buttons:
                if rect.collidepoint(pos):
                    action()
                    return True
            for rect, _, key in self.mod_buttons:
                if rect.collidepoint(pos):
                    self.toggle_mod(key)
                    return True
            for i, rect in enumerate(self.pads):
                if rect.collidepoint(pos):
                    self.touch_degree = i
                    self.press(i)
        elif e.type == pygame.MOUSEBUTTONUP and self.touch_degree is not None:
            self.release(self.touch_degree)
            self.touch_degree = None
        return True

    # ---- drawing ------------------------------------------------------
    def _text(self, font, s, color, center):
        img = font.render(s, True, color)
        self.screen.blit(img, img.get_rect(center=center))

    def _to_logical(self, p):
        return p if self.direct else to_logical(self.view, p[0], p[1])

    def _present(self):
        """Copy the portrait canvas to the real display, centred, scaled and rotated as needed."""
        v = self.view
        if not self.direct:
            surf = self.canvas
            if v["rot"]:
                surf = pygame.transform.rotate(surf, 90 if v["rot"] == 90 else -90)
            if v["scale"] != 1.0:
                surf = pygame.transform.smoothscale(surf, (v["sw"], v["sh"]))
            self.display.fill((0, 0, 0))
            self.display.blit(surf, (v["ox"], v["oy"]))
        pygame.display.flip()

    def draw(self):
        W, H = self.W, self.H
        self.screen.fill(BG)

        head = f"{NOTE_NAMES[self.key]} {SCALE_NAMES[self.scale_idx]}"
        self._text(self.f_mid, head, TEXT, (W // 2, int(H * 0.04)))
        info = f"{self.synth.preset_name}  |  vol {int(self.synth.volume * 100)}%"
        self._text(self.f_small, info, DIM, (W // 2, int(H * 0.085)))
        self._text(self.f_small, f"{self.engine.mode}  |  {int(self.tr.bpm)} BPM", DIM, (W // 2, int(H * 0.125)))

        pygame.draw.rect(self.screen, (160, 72, 82), self.exit_rect, border_radius=6)
        self._text(self.f_small, "Exit", TEXT, self.exit_rect.center)

        # beat dots, top right
        beat = int(self.tr.beat) % 4
        for i in range(4):
            r = pygame.Rect(W - 12 - (3 - i) * 12, 8, 8, 8)
            pygame.draw.rect(self.screen, PAD_ON if i == beat else PANEL, r, border_radius=2)

        if self.last_chord:
            on = bool(self.held)
            self._text(self.f_big, self.last_chord.name, TEXT if on else DIM, (W // 2, int(H * 0.235)))
            self._text(self.f_mid, " ".join(self.last_chord.note_names), DIM, (W // 2, int(H * 0.33)))
        else:
            self._text(self.f_mid, "press a chord", DIM, (W // 2, int(H * 0.235)))

        # loop status + progress bar
        label, color = LOOP_LABEL[self.looper.state]
        extra = f"  ({len(self.looper.layers)} layer{'s' if len(self.looper.layers) != 1 else ''}, {self.looper.bars} bar{'s' if self.looper.bars != 1 else ''})"
        self._text(self.f_small, label + (extra if self.looper.layers or self.looper.state != "idle" else f" ({self.looper.bars} bars)"), color, (W // 2, int(H * 0.375)))
        bar = pygame.Rect(6, int(H * 0.395), W - 12, 4)
        pygame.draw.rect(self.screen, PANEL, bar, border_radius=2)
        fill = pygame.Rect(bar.x, bar.y, int(bar.w * self.looper.progress()), bar.h)
        pygame.draw.rect(self.screen, color, fill, border_radius=2)

        for rect, label, _ in self.buttons:
            pygame.draw.rect(self.screen, PANEL, rect, border_radius=8)
            self._text(self.f_small, label, TEXT, rect.center)

        for rect, label, key in self.mod_buttons:
            on = self.mod_active(key)
            pygame.draw.rect(self.screen, PAD_ON if on else PAD, rect, border_radius=10)
            self._text(self.f_mid, label, BG if on else TEXT, rect.center)

        for i, rect in enumerate(self.pads):
            pygame.draw.rect(self.screen, PAD_ON if i in self.held else PAD, rect, border_radius=8)
            self._text(self.f_mid, str(i + 1), BG if i in self.held else TEXT, (rect.centerx, rect.bottom - 24))

        self._present()


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--fullscreen", action="store_true")
    p.add_argument("--gpio", action="store_true", help="read the 7 physical chord buttons on the GPIO pins")
    p.add_argument("--pads", action="store_true", help="also show on-screen chord pads (for testing without buttons)")
    p.add_argument("--rotate", default="auto", choices=["auto", "0", "90", "270"], help="turn the UI for a landscape screen mounted upright (try 270 if it is upside down)")
    p.add_argument("--zoom", type=float, default=1.0, help="make the window bigger when not fullscreen, e.g. --zoom 2")
    p.add_argument("--size", default="320x480", help="WIDTHxHEIGHT, portrait by default")
    args = p.parse_args()
    w, h = (int(x) for x in args.size.lower().split("x"))

    gpio_buttons = setup_gpio() if args.gpio else []  # keep references so they aren't garbage collected
    synth = Synth()
    transport = Transport(100.0)
    bus = NoteBus(synth)
    engine = PlayEngine(bus, transport)
    looper = Looper(bus, transport, click=synth.click)
    transport.start()
    synth.start()
    app = App(synth, engine, looper, transport, (w, h), args.fullscreen, args.pads, args.rotate, args.zoom)
    clock = pygame.time.Clock()
    running = True
    try:
        while running:
            for e in pygame.event.get():
                running = app.handle(e) and running
            app.draw()
            clock.tick(60)
    finally:
        # Never hang on the way out. Audio drivers sometimes stall while closing (HDMI/TV audio especially),
        # so if cleanup takes more than 2 seconds, force the program to end.
        killer = threading.Timer(2.0, lambda: os._exit(0))
        killer.daemon = True
        killer.start()
        transport.stop()
        try:
            synth.stop()
        except Exception:
            pass
        pygame.quit()


if __name__ == "__main__":
    main()
