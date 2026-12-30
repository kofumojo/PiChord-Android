"""Fitting the portrait PiChord UI onto whatever screen it runs on: centre it, scale it to fit, and
rotate it if the screen is landscape. Pure maths (no pygame) so it can be tested anywhere."""


def make_view(cw, ch, dw, dh, rot):
    """cw x ch: the UI canvas. dw x dh: the real display. rot: 0, 90 or 270 degrees."""
    rw, rh = (ch, cw) if rot in (90, 270) else (cw, ch)
    scale = min(dw / rw, dh / rh)
    if abs(scale - 1.0) < 0.005:
        scale = 1.0
    sw, sh = int(rw * scale), int(rh * scale)
    return dict(cw=cw, ch=ch, rot=rot, rw=rw, rh=rh, scale=scale, sw=sw, sh=sh, ox=(dw - sw) // 2, oy=(dh - sh) // 2)


def to_logical(v, x, y):
    """A touch/mouse position on the real display -> a position on the UI canvas."""
    rx = min(max((x - v["ox"]) / v["scale"], 0), v["rw"] - 1)
    ry = min(max((y - v["oy"]) / v["scale"], 0), v["rh"] - 1)
    if v["rot"] == 90:  # canvas was rotated counter-clockwise
        lx, ly = v["cw"] - 1 - ry, rx
    elif v["rot"] == 270:  # clockwise
        lx, ly = ry, v["ch"] - 1 - rx
    else:
        lx, ly = rx, ry
    return int(round(lx)), int(round(ly))


def to_display(v, lx, ly):
    """Inverse of to_logical (used by the tests)."""
    if v["rot"] == 90:
        rx, ry = ly, v["cw"] - 1 - lx
    elif v["rot"] == 270:
        rx, ry = v["ch"] - 1 - ly, lx
    else:
        rx, ry = lx, ly
    return v["ox"] + rx * v["scale"], v["oy"] + ry * v["scale"]
