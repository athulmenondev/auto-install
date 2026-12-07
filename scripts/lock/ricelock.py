#!/usr/bin/env python3
"""ricelock - a small GTK 3 / Cairo lock screen for X11 + i3.

Exit codes:  0 = unlocked,  1 = could not grab input (let a wrapper fall back
to i3lock),  2 = no display / bad usage.

Flags:
  --preview     one normal window on the primary monitor, no grab, Esc quits
  --no-grab     skip the seat grab (debugging only - NOT a real lock)
  --no-capture  do not screenshot the desktop; use the wallpaper instead

Deps (Debian/Ubuntu): python3-gi python3-gi-cairo gir1.2-gtk-3.0
                      gir1.2-pango-1.0 python3-pam  (or a sibling `pam_auth`)
"""

import argparse
import getpass
import math
import os
import socket
import subprocess
import sys
import threading
import time

import cairo
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GdkPixbuf", "2.0")
gi.require_version("Pango", "1.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Gdk, GdkPixbuf, GLib, Gtk, Pango, PangoCairo  # noqa: E402

# ─────────────────────────────────────────────────────────────────────────────
# 1. Theme, fonts & runtime config
# ─────────────────────────────────────────────────────────────────────────────

# Hex strings (#RRGGBB or #RRGGBBAA). One source of truth for Cairo *and* CSS.
PAPER = "#EEE9DF"      # primary text / light surface
PAPER2 = "#CFC8BA"     # secondary text
PAPER3 = "#8F897D"     # tertiary / muted text
HAIRLINE = "#EEE9DF2E" # 1px borders (about 18% alpha)
SIGNAL = "#FF5A36"     # accent
SIGNAL_HI = "#FF7A5C"  # accent, hovered
ERROR = "#E5484D"
SUCCESS = "#5FD09B"
SURFACE = "#121214"    # dark base
FIELD = "#1B1B1F"      # input background
DIAL = "#2A2A30"       # raised / disabled elements

FONT_UI = "Noto Sans"
FONT_DISPLAY = "Anurati"
FONT_MONO = "Hack Nerd Font"
FONT_DETAIL = "Black Sansa Free"         # date, name, user@host; check name: fc-list | grep -i sansa
FONT_DETAIL_WEIGHT = Pango.Weight.HEAVY  # if fc-list shows a separate "... Heavy" family, use NORMAL


def stack(*families):
    """Pango accepts a comma separated family list = per-glyph fallback."""
    return ",".join(families)


DISPLAY_STACK = stack(FONT_DISPLAY, FONT_UI, FONT_MONO)

HOME = os.path.expanduser("~")
USER = os.environ.get("USER") or getpass.getuser()
WALL = os.environ.get("RICELOCK_WALL") or os.path.join(HOME, "Pictures", "wallpaper.jpg")
FACE = os.path.join(HOME, ".face")
NAME = os.environ.get("RICELOCK_NAME") or USER
HOST = os.environ.get("RICELOCK_HOST") or socket.gethostname()

# Override-redirect windows sit above i3 and are placed exactly per monitor,
# which is what you want for a locker. Set False to use fullscreen toplevels.
OVERRIDE_REDIRECT = True

BLUR_FACTOR = 10     # downscale divisor for the blur
FADE_IN_S = 0.9
FADE_OUT_S = 0.35

# Password field / card motion
DOT_R = 5.5          # password dot radius (px)
DOT_SPACING = 21     # centre-to-centre (shrinks when the field gets crowded)
DOT_IN_S = 0.26      # pop-in duration
DOT_OUT_S = 0.18     # shrink-out duration
RIPPLE_S = 0.55      # expanding ring that follows a dot into existence
ENTER_S = 0.62       # card entrance duration
SHAKE_S = 0.55       # error shake duration

_parser = argparse.ArgumentParser(prog="ricelock", description="GTK lock screen for i3")
_parser.add_argument("--preview", action="store_true")
_parser.add_argument("--no-grab", action="store_true")
_parser.add_argument("--no-capture", action="store_true")
ARGS = _parser.parse_args()
PREVIEW = ARGS.preview
NO_GRAB = ARGS.no_grab or PREVIEW
NO_CAPTURE = ARGS.no_capture

# Shared runtime state
WINDOWS = []   # Gtk.Window per monitor
STATES = []    # one dict per monitor: capture pixbuf + lazily built surfaces
UI = {         # widgets + animation/phase state
    "fade": 0.0,
    "phase": "in",     # in -> idle -> out
    "phase_t0": 0.0,
    "busy": False,
    "grabbed": False,
    "closing": False,
}
EXIT_CODE = 0
T0 = time.monotonic()


def parse_color(c):
    c = c.lstrip("#")
    r, g, b = (int(c[i:i + 2], 16) / 255.0 for i in (0, 2, 4))
    a = int(c[6:8], 16) / 255.0 if len(c) == 8 else 1.0
    return r, g, b, a


def css_color(c, alpha=1.0):
    r, g, b, a = parse_color(c)
    return "rgba(%d,%d,%d,%.3f)" % (round(r * 255), round(g * 255), round(b * 255), a * alpha)


def install_css():
    """The password entry is an invisible input sink - the visible field is
    painted by Cairo. All we need from CSS is "do not draw anything"."""
    css = """
    #pw {{
        background-image: none;
        background-color: transparent;
        color: transparent;          /* dots are drawn by the prompt card */
        caret-color: transparent;
        border: none;
        box-shadow: none;
        outline: none;
        padding: 0;
        margin: 0;
        font-family: "{ui}";
    }}
    #pw:focus {{ border: none; box-shadow: none; outline: none; }}
    #pw selection {{ background-color: transparent; }}
    """.format(ui=FONT_UI)
    provider = Gtk.CssProvider()
    provider.load_from_data(css.encode())
    Gtk.StyleContext.add_provider_for_screen(
        Gdk.Screen.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
    )


# ─────────────────────────────────────────────────────────────────────────────
# 2. Drawing & easing helpers
# ─────────────────────────────────────────────────────────────────────────────

def set_source(cr, color, alpha=1.0):
    r, g, b, a = parse_color(color)
    cr.set_source_rgba(r, g, b, a * alpha)


def mix_color(c1, c2, t):
    """Blend two hex colours; returns an (r, g, b, a) tuple."""
    r1, g1, b1, a1 = parse_color(c1)
    r2, g2, b2, a2 = parse_color(c2)
    t = clamp(t)
    return (r1 + (r2 - r1) * t, g1 + (g2 - g1) * t,
            b1 + (b2 - b1) * t, a1 + (a2 - a1) * t)


def set_source_mix(cr, c1, c2, t, alpha=1.0):
    r, g, b, a = mix_color(c1, c2, t)
    cr.set_source_rgba(r, g, b, a * alpha)


def clamp(x, lo=0.0, hi=1.0):
    return lo if x < lo else hi if x > hi else x


def lerp(a, b, t):
    return a + (b - a) * t


def ease_out_cubic(x):
    x = clamp(x)
    return 1.0 - (1.0 - x) ** 3


def ease_in_out(x):
    x = clamp(x)
    return x * x * (3.0 - 2.0 * x)


def ease_out_back(x, c1=1.70158):
    """Overshoots slightly past 1.0 then settles - gives dots a soft 'pop'."""
    x = clamp(x)
    c3 = c1 + 1.0
    return 1.0 + c3 * (x - 1.0) ** 3 + c1 * (x - 1.0) ** 2


def ellipsize(cr, text, size, family, max_w):
    """Trim a string with an ellipsis so it fits inside `max_w` pixels."""
    w, _ = measure_text(cr, text, size, family)
    if w <= max_w:
        return text
    for cut in range(len(text) - 1, 0, -1):
        w, _ = measure_text(cr, text[:cut] + "\u2026", size, family)
        if w <= max_w:
            return text[:cut] + "\u2026"
    return text[:1] + "\u2026"


def rounded_path(cr, x, y, w, h, r):
    """Append a rounded rectangle to the current path."""
    r = max(0.0, min(r, w / 2.0, h / 2.0))
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    cr.close_path()


def _font_desc(size, family, weight=Pango.Weight.NORMAL):
    fd = Pango.FontDescription()
    fd.set_family(family)
    fd.set_weight(weight)
    fd.set_absolute_size(size * Pango.SCALE)
    return fd


def measure_text(cr, text, size, family=FONT_UI, weight=Pango.Weight.NORMAL, spacing=0.0):
    """Pixel (width, height) of a single line, without drawing it."""
    layout = PangoCairo.create_layout(cr)
    layout.set_font_description(_font_desc(size, family, weight))
    if spacing:
        attrs = Pango.AttrList()
        attrs.insert(Pango.attr_letter_spacing_new(int(spacing * Pango.SCALE)))
        layout.set_attributes(attrs)
    layout.set_text(text, -1)
    return layout.get_pixel_size()


def draw_text(cr, text, x, y, size, color, family=FONT_UI, weight=Pango.Weight.NORMAL,
              align="left", valign="top", alpha=1.0, spacing=0.0):
    """Draw one line with PangoCairo. (x, y) is top-left / top-centre / top-right
    depending on `align`; valign="middle" centres vertically on y.
    Returns the pixel (width, height)."""
    layout = PangoCairo.create_layout(cr)
    layout.set_font_description(_font_desc(size, family, weight))
    if spacing:
        attrs = Pango.AttrList()
        attrs.insert(Pango.attr_letter_spacing_new(int(spacing * Pango.SCALE)))
        layout.set_attributes(attrs)
    layout.set_text(text, -1)
    w, h = layout.get_pixel_size()
    eff_w = w - spacing  # Pango adds trailing letter-spacing; ignore it when aligning
    if align == "center":
        x -= eff_w / 2.0
    elif align == "right":
        x -= eff_w
    if valign == "middle":
        y -= h / 2.0
    cr.save()
    set_source(cr, color, alpha)
    cr.move_to(x, y)
    PangoCairo.show_layout(cr, layout)
    cr.restore()
    cr.new_path()
    return w, h


def circular_avatar(cr, cx, cy, r, alpha=1.0):
    """Draw ~/.face clipped to a circle. Cached per radius. Falls back to a
    FIELD disc with a PAPER monogram when the file is missing/unreadable."""
    d = int(round(2 * r))
    cached = UI.get("avatar")
    if cached is None or cached[0] != d:
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, d, d)
        c = cairo.Context(surf)
        c.arc(d / 2.0, d / 2.0, d / 2.0, 0, 2 * math.pi)
        c.clip()
        pb = None
        try:
            pb = GdkPixbuf.Pixbuf.new_from_file(FACE)
        except GLib.Error:
            pb = None
        if pb is not None:
            pw, ph = pb.get_width(), pb.get_height()
            s = max(d / pw, d / ph)
            pb = pb.scale_simple(int(math.ceil(pw * s)), int(math.ceil(ph * s)),
                                 GdkPixbuf.InterpType.BILINEAR)
            Gdk.cairo_set_source_pixbuf(c, pb, (d - pb.get_width()) / 2.0, (d - pb.get_height()) / 2.0)
            c.paint()
        else:
            set_source(c, FIELD)
            c.paint()
            draw_text(c, (NAME[:1] or "?").upper(), d / 2.0, d / 2.0, d * 0.45, PAPER,
                      family=DISPLAY_STACK, align="center", valign="middle")
        c.reset_clip()
        c.arc(d / 2.0, d / 2.0, d / 2.0 - 0.75, 0, 2 * math.pi)
        set_source(c, HAIRLINE)
        c.set_line_width(1.5)
        c.stroke()
        UI["avatar"] = cached = (d, surf)
    cr.save()
    cr.set_source_surface(cached[1], cx - d / 2.0, cy - d / 2.0)
    cr.paint_with_alpha(alpha)
    cr.restore()


# ─────────────────────────────────────────────────────────────────────────────
# 3. Authentication & background capture
# ─────────────────────────────────────────────────────────────────────────────

def pam_auth(user, password):
    """Return (ok, error_message). Tries python3-pam, then a sibling `pam_auth`
    executable (argv: user, password on stdin, exit 0 = success)."""
    try:
        import pam  # python3-pam
    except ImportError:
        pam = None

    if pam is not None:
        try:
            p = pam.pam()
            if p.authenticate(user, password, service="login"):
                return True, ""
            reason = (p.reason or "").strip()
            if not reason or "failure" in reason.lower():
                reason = "Incorrect password"
            return False, reason
        except Exception as e:  # noqa: BLE001 - never let auth crash the locker
            return False, "PAM error: %s" % e

    helper = os.path.join(os.path.dirname(os.path.abspath(__file__)), "pam_auth")
    if os.access(helper, os.X_OK):
        try:
            res = subprocess.run([helper, user], input=password + "\n", text=True,
                                 capture_output=True, timeout=30)
            return (True, "") if res.returncode == 0 else (False, "Incorrect password")
        except Exception as e:  # noqa: BLE001
            return False, "pam_auth failed: %s" % e

    return False, "No PAM backend: install python3-pam or put a pam_auth executable next to ricelock.py"


def capture_monitors(display):
    """Screenshot the root window once, then cut one pixbuf per monitor.
    Must run BEFORE the lock windows are mapped. Assumes GDK_SCALE=1."""
    n = display.get_n_monitors()
    out = [None] * n
    if NO_CAPTURE:
        return out
    try:
        root = Gdk.get_default_root_window()
        full = Gdk.pixbuf_get_from_window(root, 0, 0, root.get_width(), root.get_height())
        if full is None:
            return out
        fw, fh = full.get_width(), full.get_height()
        for i in range(n):
            g = display.get_monitor(i).get_geometry()
            x = int(clamp(g.x, 0, fw - 1))
            y = int(clamp(g.y, 0, fh - 1))
            cw, ch = min(g.width, fw - x), min(g.height, fh - y)
            if cw > 0 and ch > 0:
                out[i] = full.new_subpixbuf(x, y, cw, ch).copy()  # copy() detaches from `full`
    except Exception as e:  # noqa: BLE001
        print("ricelock: capture failed: %s" % e, file=sys.stderr)
    return out


def blur_pixbuf(pb, factor=8, passes=2):
    """Cheap blur: repeatedly shrink then stretch back. Each pass is wider."""
    w, h = pb.get_width(), pb.get_height()
    for i in range(passes):
        f = max(2, int(factor * (1.6 ** i)))
        small = pb.scale_simple(max(1, w // f), max(1, h // f), GdkPixbuf.InterpType.BILINEAR)
        pb = small.scale_simple(w, h, GdkPixbuf.InterpType.BILINEAR)
    return pb


def load_wall(path, w, h):
    """Load an image and cover-fit (scale + centre-crop) it to w x h."""
    try:
        pb = GdkPixbuf.Pixbuf.new_from_file(path)
    except GLib.Error:
        return None
    pw, ph = pb.get_width(), pb.get_height()
    s = max(w / pw, h / ph)
    sw, sh = int(math.ceil(pw * s)), int(math.ceil(ph * s))
    pb = pb.scale_simple(sw, sh, GdkPixbuf.InterpType.BILINEAR)
    x, y = max(0, (sw - w) // 2), max(0, (sh - h) // 2)
    return pb.new_subpixbuf(x, y, min(w, sw), min(h, sh)).copy()


# ─────────────────────────────────────────────────────────────────────────────
# 4. Canvas rendering & time readout
# ─────────────────────────────────────────────────────────────────────────────

def layout(w, h):
    """One place for vertical rhythm, shared by the canvas and the prompt card."""
    S = clamp(h * 0.13, 60, 140)  # clock font size drives everything else
    L = {"S": S, "clock_y": h * 0.12}
    L["wk_size"] = S * 0.20
    L["wk_y"] = L["clock_y"] + S * 1.32
    L["date_size"] = S * 0.17
    L["date_y"] = L["wk_y"] + L["wk_size"] * 1.6
    L["r"] = clamp(h * 0.06, 34, 62)
    L["avatar_cy"] = L["date_y"] + L["date_size"] * 1.6 + S * 0.45 + L["r"]
    L["name_y"] = L["avatar_cy"] + L["r"] + 16
    L["name_size"] = clamp(S * 0.16, 15, 24)
    L["host_y"] = L["name_y"] + L["name_size"] * 1.7
    L["host_size"] = clamp(S * 0.09, 11, 14)
    L["prompt_y"] = L["host_y"] + L["host_size"] * 1.6 + 22
    return L


def init_resources(state, w, h):
    """(Re)build everything that depends on the widget size. Called lazily
    from the draw handler so we know the real allocation."""
    state["size"] = (w, h)
    base = state["capture"]
    sharp = blur = None
    src = None
    if base is not None:
        if (base.get_width(), base.get_height()) != (w, h):
            base = base.scale_simple(w, h, GdkPixbuf.InterpType.BILINEAR)
        sharp = Gdk.cairo_surface_create_from_pixbuf(base, 1, None)
        src = base
    else:
        src = load_wall(WALL, w, h)
    if src is not None:
        blur = Gdk.cairo_surface_create_from_pixbuf(blur_pixbuf(src, BLUR_FACTOR), 1, None)
    else:  # nothing to show: plain gradient so the lock still looks intentional
        fb = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
        fc = cairo.Context(fb)
        g = cairo.LinearGradient(0, 0, 0, h)
        r1, g1, b1, _ = parse_color(SURFACE)
        r2, g2, b2, _ = parse_color(DIAL)
        g.add_color_stop_rgba(0, r1, g1, b1, 1)
        g.add_color_stop_rgba(1, r2, g2, b2, 1)
        fc.set_source(g)
        fc.rectangle(0, 0, w, h)
        fc.fill()
        blur = fb

    # The dim layer and the vignette never change, but evaluating a radial
    # gradient over the whole screen costs ~50ms per frame at 1080p. Bake
    # them into a single surface once and blit that instead.
    vig = cairo.RadialGradient(w / 2.0, h / 2.0, min(w, h) * 0.35, w / 2.0, h / 2.0, math.hypot(w, h) / 2.0)
    vig.add_color_stop_rgba(0, 0, 0, 0, 0.0)
    vig.add_color_stop_rgba(1, 0, 0, 0, 0.55)
    shade = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
    sc = cairo.Context(shade)
    set_source(sc, SURFACE, 0.45)
    sc.rectangle(0, 0, w, h)
    sc.fill()
    sc.set_source(vig)
    sc.paint()
    state.update(sharp=sharp, blur=blur, shade=shade)


def draw_background(cr, w, h, state, t, fade):
    """Sharp desktop capture -> blurred copy crossfades in with `fade`, with a
    slow drift/zoom-settle, a dim layer and a vignette."""
    set_source(cr, SURFACE)
    cr.paint()
    if state["sharp"] is not None:
        cr.set_source_surface(state["sharp"], 0, 0)
        cr.paint()
    if state["blur"] is not None:
        k = ease_out_cubic(t / 1.6)
        s = 1.03 + 0.03 * (1.0 - k)            # settles to 3% overscan
        dx, dy = math.sin(t * 0.13) * 6, math.cos(t * 0.11) * 4
        cr.save()
        cr.translate(w / 2.0 + dx, h / 2.0 + dy)
        cr.scale(s, s)
        cr.translate(-w / 2.0, -h / 2.0)
        cr.set_source_surface(state["blur"], 0, 0)
        cr.paint_with_alpha(fade)
        cr.restore()
    shade = state.get("shade")
    if shade is not None:                      # dim + vignette, pre-baked
        cr.set_source_surface(shade, 0, 0)
        cr.paint_with_alpha(fade)


def draw_clock(cr, w, h, fade):
    """Time + date readout and identity block, drifting up slightly on fade-in."""
    L = layout(w, h)
    a = ease_out_cubic(fade)
    rise = (1.0 - a) * 14
    cx = w / 2.0
    now = time.localtime()

    # Big time: Noto Sans Light (Anurati has no digits, so don't rely on it here)
    draw_text(cr, time.strftime("%H:%M", now), cx, L["clock_y"] + rise, L["S"], PAPER,
              family=FONT_UI, weight=Pango.Weight.LIGHT, align="center", alpha=a, spacing=2)
    # Weekday in the display face, date in the UI face
    draw_text(cr, time.strftime("%A", now).upper(), cx, L["wk_y"] + rise, L["wk_size"], SIGNAL,
              family=DISPLAY_STACK, align="center", alpha=a, spacing=L["wk_size"] * 0.35)
    draw_text(cr, time.strftime("%-d %B %Y", now), cx, L["date_y"] + rise, L["date_size"], PAPER2,
              family=stack(FONT_DETAIL, FONT_UI), weight=FONT_DETAIL_WEIGHT,
              align="center", alpha=a)

    circular_avatar(cr, cx, L["avatar_cy"] + rise, L["r"], alpha=a)
    draw_text(cr, NAME, cx, L["name_y"] + rise, L["name_size"], PAPER,
              family=stack(FONT_DETAIL, FONT_UI), weight=FONT_DETAIL_WEIGHT,
              align="center", alpha=a)
    draw_text(cr, "%s@%s" % (USER, HOST), cx, L["host_y"] + rise, L["host_size"], PAPER3,
              family=stack(FONT_DETAIL, FONT_UI), weight=FONT_DETAIL_WEIGHT,
              align="center", alpha=a)


def make_draw(state, primary):
    """Return a 'draw' handler bound to one monitor's state."""
    def on_draw(widget, cr):
        w, h = widget.get_allocated_width(), widget.get_allocated_height()
        if state.get("size") != (w, h):
            init_resources(state, w, h)
        t = time.monotonic() - T0
        fade = UI["fade"]
        draw_background(cr, w, h, state, t, fade)
        if primary:
            draw_clock(cr, w, h, fade)
        return False
    return on_draw


# ─────────────────────────────────────────────────────────────────────────────
# 5. The unlock card - everything below is painted by Cairo
# ─────────────────────────────────────────────────────────────────────────────

def card_metrics(w, h):
    """Geometry of the unlock card, derived from the monitor size."""
    s = clamp(min(w, h) / 860.0, 0.80, 1.20)
    bleed = int(round(14 * s))          # room for the error shake
    pad = 26 * s
    card_w = 384 * s
    radius = 22 * s
    title_size = 15 * s
    field_h = 52 * s
    status_h = 16 * s
    btn_h = 44 * s
    inner_w = card_w - 2 * pad

    y = pad
    pill_y = y
    y += 3 * s                          # accent pill
    y += 13 * s                         # pill -> title
    title_y = y
    y += title_size * 1.35
    y += 6 * s
    field_y = y
    y += field_h
    y += 12 * s
    status_y = y
    y += status_h
    y += 14 * s
    btn_y = y
    y += btn_h
    card_h = y + pad

    L = layout(w, h)
    card_top = min(L["prompt_y"], h - card_h - 26 * s)
    card_top = max(card_top, L["host_y"] + L["host_size"] + 10 * s)

    return {
        "s": s, "bleed": bleed, "card_w": card_w, "card_h": card_h,
        "total_w": card_w + 2 * bleed, "total_h": card_h + 2 * bleed,
        "pad": pad, "inner_w": inner_w, "radius": radius,
        "title_size": title_size, "title_y": title_y, "pill_y": pill_y,
        "field_y": field_y, "field_h": field_h, "status_y": status_y,
        "btn_y": btn_y, "btn_h": btn_h, "btn_w": 148 * s, "card_top": card_top,
    }


class Prompt:
    """The unlock card, painted entirely with Cairo.

    A transparent Gtk.Entry stays on top of the drawn field so that typing,
    pasting, IME and the caret position keep working natively; everything
    the user actually sees - glass panel, dots, caret, glow, button - is
    drawn here and animated frame by frame.
    """

    def __init__(self):
        self.area = None
        self.entry = None
        self.ov = None
        self.m = card_metrics(1920, 1080)

        self.enter_t = 0.0          # card entrance progress (seconds)
        self.focus = 0.0            # 0..1 field focus glow
        self.hover = 0.0            # 0..1 button hover
        self.press = 0.0            # 0..1 button press
        self.busy = False
        self.spin = 0.0             # spinner angle
        self.success_t = -1.0       # >=0 while the success check draws in

        self.shake_t = 0.0          # error shake
        self.shake_amp = 0.0
        self.nudge_t = 0.0          # "empty password" nudge

        self.status_text = ""
        self.status_err = False
        self.status_a = 0.0
        self.status_target = 0.0
        self.hint_a = 0.0

        self.caps = False
        self.caps_a = 0.0

        self.pointer = [0.0, 0.0]   # smoothed pointer position (card space)
        self.pointer_to = [0.0, 0.0]
        self.pointer_a = 0.0
        self.pointer_a_to = 0.0

        self.dots = []              # {"idx", "born", "dying"}
        self.disp_n = 0.0
        self.ph = 1.0               # placeholder alpha
        self.text = ""
        self.caret_idx = 0
        self.caret_x = 0.0
        self.caret_to = 0.0
        self.caret_on = True

        self.ticking = False
        self._dirty = True
        self._blink_dirty = True
        self._sized = False
        self.clock = None          # optional time source (preview harness)
        self._last = time.monotonic()

    # ── construction ───────────────────────────────────────────

    def build(self):
        """Create the widgets: a drawing area (the card) with an invisible
        entry floating exactly on top of the drawn password field."""
        area = Gtk.DrawingArea()
        area.set_can_focus(False)
        area.add_events(Gdk.EventMask.POINTER_MOTION_MASK |
                        Gdk.EventMask.LEAVE_NOTIFY_MASK |
                        Gdk.EventMask.BUTTON_PRESS_MASK |
                        Gdk.EventMask.BUTTON_RELEASE_MASK)
        area.connect("draw", self.on_draw)
        area.connect("motion-notify-event", self.on_motion)
        area.connect("leave-notify-event", self.on_leave)
        area.connect("button-press-event", self.on_press)
        area.connect("button-release-event", self.on_release)
        self.area = area

        entry = Gtk.Entry()
        entry.set_name("pw")
        entry.set_visibility(False)
        entry.set_input_purpose(Gtk.InputPurpose.PASSWORD)
        entry.set_can_focus(True)
        entry.set_width_chars(1)
        entry.connect("changed", self.on_changed)
        entry.connect("activate", submit)
        self.entry = entry

        ov = Gtk.Overlay()
        ov.add(area)
        ov.add_overlay(entry)
        self.ov = ov

        self.kick()          # the card animates itself in
        return ov

    def set_viewport(self, w, h):
        """Re-scale the card for a new monitor size."""
        m = card_metrics(w, h)
        changed = (m["total_w"] != self.m["total_w"] or
                   m["total_h"] != self.m["total_h"])
        self.m = m
        if changed or not self._sized:
            self._sized = True
            if self.area is not None:
                self.area.set_size_request(int(m["total_w"]), int(m["total_h"]))
            if self.entry is not None:
                self.entry.set_size_request(int(m["inner_w"]), int(m["field_h"]))
                self.entry.set_margin_start(int(m["bleed"] + m["pad"]))
                self.entry.set_margin_top(int(m["bleed"] + m["field_y"]))
        self.caret_x = self.caret_to

    # ── input plumbing ─────────────────────────────────────────

    def on_changed(self, entry):
        """Diff the text length against the live dots: spawn or retire dots."""
        text = entry.get_text()
        now = time.monotonic()
        self.text = text
        live = [d for d in self.dots if d["dying"] is None]
        n = len(text)
        if n > len(live):
            for k in range(n - len(live)):            # paste -> small stagger
                self.dots.append({"idx": len(live) + k, "born": now + k * 0.028,
                                  "dying": None})
        elif n < len(live):
            for k, d in enumerate(reversed(live[n:])):  # newest dot leaves first
                d["dying"] = now + k * 0.022
        if self.status_a > 0.01 and not UI["busy"]:
            self.set_status("", error=False)
        self.kick()

    def on_motion(self, widget, event):
        self.pointer_to = [event.x, event.y]
        self.pointer_a_to = 1.0
        self.kick()

    def on_leave(self, widget, event):
        self.pointer_a_to = 0.0
        self.hover = 0.0
        self.kick()

    def on_press(self, widget, event):
        x, y = event.x, event.y
        if self.hit_button(x, y):
            self.press = 1.0
            self.kick()
            return True
        if self.hit_field(x, y):
            if self.entry is not None:
                self.entry.grab_focus()
        return True

    def on_release(self, widget, event):
        was_pressed = self.press > 0.5
        self.press = 0.0
        if was_pressed and self.hit_button(event.x, event.y):
            self.kick()
            GLib.idle_add(lambda: self.entry.grab_focus() if self.entry else None)
            submit()
        else:
            self.kick()
        return True

    def hit_field(self, x, y):
        m = self.m
        fx, fy = m["bleed"] + m["pad"], m["bleed"] + m["field_y"]
        return fx <= x <= fx + m["inner_w"] and fy <= y <= fy + m["field_h"]

    def hit_button(self, x, y):
        m = self.m
        bx = m["bleed"] + m["card_w"] / 2.0 - m["btn_w"] / 2.0
        by = m["bleed"] + m["btn_y"]
        return bx <= x <= bx + m["btn_w"] and by <= y <= by + m["btn_h"]

    # ── state changes ──────────────────────────────────────────

    def set_caps(self, on):
        if on != self.caps:
            self.caps = on
            self.kick()

    def set_busy(self, on):
        self.busy = on
        if on:
            self.spin = 0.0
        self.kick()

    def set_status(self, text, error=False):
        self.status_text = text
        self.status_err = error
        self.status_target = 1.0 if text else 0.0
        self.kick()

    def shake(self):
        """Wrong password: the card flinches."""
        self.shake_t = 0.0
        self.shake_amp = 1.0
        self.kick()

    def nudge(self):
        """Empty password: the field gives a small tap."""
        self.nudge_t = 0.0
        self.kick()

    def succeed(self):
        self.success_t = 0.0
        self.kick()

    # ── animation ──────────────────────────────────────────────

    def kick(self):
        """Something changed - ask for a repaint."""
        self._dirty = True
        if self.area is not None:
            self.area.queue_draw()

    def needs_paint(self):
        """True while anything on the card is still moving."""
        if self._dirty:
            return True
        if self.enter_t < ENTER_S:
            return True
        if self.busy:
            return True
        if 0.0 <= self.success_t < 1.0:
            return True
        if self.shake_amp > 0.001 or self.nudge_t > 0.001:
            return True
        if abs(self.focus - self._focus_target()) > 0.002:
            return True
        if abs(self.hover - self._hover_target()) > 0.002:
            return True
        if self.press > 0.002:
            return True
        if abs(self.pointer_a - self.pointer_a_to) > 0.002:
            return True
        if abs(self.pointer[0] - self.pointer_to[0]) > 0.3 or \
                abs(self.pointer[1] - self.pointer_to[1]) > 0.3:
            return True
        if abs(self.status_a - self.status_target) > 0.004:
            return True
        if abs(self.caps_a - (1.0 if self.caps else 0.0)) > 0.004:
            return True
        if abs(self.caret_x - self.caret_to) > 0.3:
            return True
        if self._blink_dirty:
            return True
        if self._dots_animating():
            return True
        return False
        if self.enter_t < ENTER_S:
            return True
        if self.busy:
            return True
        if 0.0 <= self.success_t < 1.0:
            return True
        if self.shake_amp > 0.001 or self.nudge_t > 0.001:
            return True
        if abs(self.focus - self._focus_target()) > 0.002:
            return True
        if abs(self.hover - self._hover_target()) > 0.002:
            return True
        if abs(self.press - 0.0) > 0.002:
            return True
        if abs(self.pointer_a - self.pointer_a_to) > 0.002:
            return True
        if abs(self.pointer[0] - self.pointer_to[0]) > 0.3 or \
                abs(self.pointer[1] - self.pointer_to[1]) > 0.3:
            return True
        if abs(self.status_a - self.status_target) > 0.004:
            return True
        if abs(self.caps_a - (1.0 if self.caps else 0.0)) > 0.004:
            return True
    def _focus_target(self):
        if self.entry is None:
            return 0.0
        return 1.0 if self.entry.has_focus() else 0.0

    def _hover_target(self):
        if self.pointer_a_to < 0.5:
            return 0.0
        return 1.0 if self.hit_button(self.pointer_to[0], self.pointer_to[1]) else 0.0

    def _dots_animating(self, now=None):
        now = now or time.monotonic()
        if abs(self.disp_n - len(self.text)) > 0.005:
            return True
        if abs(self.ph - (0.0 if self.text else 1.0)) > 0.005:
            return True
        for d in self.dots:
            if d["dying"] is not None or now < d["born"] + DOT_IN_S:
                return True
        return False

    def advance(self, dt, now):
        """Advance every animation by dt seconds. Called once per frame."""
        k = 1.0 - math.exp(-dt * 14.0)          # frame-rate independent easing
        self.enter_t += dt
        # caret blink (time based, so it never stutters)
        on = (now % 1.1) < 0.66
        if on != self.caret_on:
            self.caret_on = on
            self._blink_dirty = True
        self.focus += (self._focus_target() - self.focus) * k
        self.hover += (self._hover_target() - self.hover) * k
        self.press += (0.0 - self.press) * k
        self.pointer_a += (self.pointer_a_to - self.pointer_a) * k
        self.pointer[0] += (self.pointer_to[0] - self.pointer[0]) * k
        self.pointer[1] += (self.pointer_to[1] - self.pointer[1]) * k
        self.status_a += (self.status_target - self.status_a) * k
        hint_target = 1.0 if (not self.status_text and not self.busy and
                              self.success_t < 0.0) else 0.0
        self.hint_a += (hint_target - self.hint_a) * k
        self.caps_a += ((1.0 if self.caps else 0.0) - self.caps_a) * k
        if self.busy:
            self.spin = (self.spin + dt * 5.2) % (2 * math.pi)
        if self.success_t >= 0.0:
            self.success_t = min(1.4, self.success_t + dt)
        if self.shake_amp > 0.001:
            self.shake_t += dt
            self.shake_amp = max(0.0, 1.0 - self.shake_t / SHAKE_S)
        if self.nudge_t > 0.001:
            self.nudge_t += dt

        # dots
        live = [d for d in self.dots if d["dying"] is None]
        self.disp_n += (len(live) - self.disp_n) * k
        self.ph += ((0.0 if self.text else 1.0) - self.ph) * k
        if abs(self.disp_n - len(live)) < 0.005:
            self.disp_n = float(len(live))
        if abs(self.ph - (0.0 if self.text else 1.0)) < 0.005:
            self.ph = 0.0 if self.text else 1.0

        # caret: where is the entry's cursor?
        if self.entry is not None:
            try:
                pos = self.entry.get_position()
                self.caret_idx = max(0, min(pos[1], len(self.text)))
            except Exception:  # noqa: BLE001
                self.caret_idx = len(self.text)
        self.caret_to = self._caret_target_x()
        self.caret_x += (self.caret_to - self.caret_x) * (1.0 - math.exp(-dt * 22.0))

    # ── geometry helpers ───────────────────────────────────────

    def _dot_spacing(self, n):
        m = self.m
        if n <= 0:
            return DOT_SPACING * m["s"]
        return min(DOT_SPACING * m["s"], (m["inner_w"] - 44 * m["s"]) / n)

    def _content_x(self):
        m = self.m
        return m["bleed"] + m["pad"] + 20 * m["s"]

    def _caret_target_x(self):
        m = self.m
        if not self.text or self.caret_idx <= 0:
            return self._content_x()
        sp = self._dot_spacing(len(self.text))
        return (self._content_x() + (self.caret_idx - 1) * sp +
                DOT_R * m["s"] * 2 + 4 * m["s"])

    # ── painting ───────────────────────────────────────────────

    def on_draw(self, widget, cr):
        self._dirty = False
        self._blink_dirty = False
        self.render(cr)

    def render(self, cr):
        """Paint the whole card. `cr` origin = top-left of the card area."""
        m = self.m
        s = m["s"]
        now = self.clock() if self.clock else time.monotonic()

        p = clamp(self.enter_t / ENTER_S)
        ease = ease_out_cubic(p)
        shake_x = 0.0
        shake_rot = 0.0
        if self.shake_amp > 0.001:
            shake_x = math.sin(self.shake_t * 46.0) * 9.0 * s * self.shake_amp
            shake_rot = math.sin(self.shake_t * 46.0) * 0.010 * self.shake_amp
        nudge_x = 0.0
        if self.nudge_t > 0.001:
            nudge_x = math.sin(self.nudge_t * 52.0) * 5.0 * s * max(0.0, 1.0 - self.nudge_t / 0.35)

        cx = m["bleed"] + m["card_w"] / 2.0
        cy = m["bleed"] + m["card_h"] / 2.0
        scale = 0.94 + 0.06 * ease
        rise = (1.0 - ease) * 18 * s

        cr.save()
        cr.translate(cx + shake_x, cy + rise)
        cr.rotate(shake_rot)
        cr.scale(scale, scale)
        cr.translate(-cx, -cy)

        self._draw_panel(cr, m)

        # staggered children
        self._draw_head(cr, m, self._child(ease, 0.00))
        self._draw_field(cr, m, self._child(ease, 0.14), nudge_x, now)
        self._draw_status(cr, m, self._child(ease, 0.24))
        self._draw_button(cr, m, self._child(ease, 0.30))
        cr.restore()

    @staticmethod
    def _child(ease, delay):
        """Alpha + offset factor for a staggered entrance."""
        t = clamp((ease - delay) / max(1e-6, 1.0 - delay))
        return ease_out_cubic(t)

    def _draw_panel(self, cr, m):
        s = m["s"]
        x0, y0 = m["bleed"], m["bleed"]
        w, h = m["card_w"], m["card_h"]
        r = m["radius"]

        # success glow
        if self.success_t >= 0.0:
            g = clamp(self.success_t / 0.5)
            for spread, al in ((18, 0.05), (11, 0.07), (5, 0.09)):
                set_source(cr, SUCCESS, al * g)
                rounded_path(cr, x0 - spread, y0 - spread, w + 2 * spread,
                             h + 2 * spread, r + spread)
                cr.fill()

        # soft shadow (layered rounded rects - cheap stand-in for a blur)
        for spread, al in ((20, 0.05), (14, 0.05), (9, 0.06), (5, 0.07), (2, 0.08)):
            cr.save()
            set_source(cr, "#000000", al)
            rounded_path(cr, x0 - spread, y0 - spread + 16 * s,
                         w + 2 * spread, h + 2 * spread, r + spread)
            cr.fill()
            cr.restore()

        cr.save()
        rounded_path(cr, x0, y0, w, h, r)
        cr.clip()

        # glass body
        g = cairo.LinearGradient(0, y0, 0, y0 + h)
        g.add_color_stop_rgba(0, 0.132, 0.132, 0.156, 0.90)
        g.add_color_stop_rgba(1, 0.058, 0.058, 0.070, 0.86)
        cr.set_source(g)
        cr.paint()

        # top sheen
        sh = cairo.LinearGradient(0, y0, 0, y0 + h * 0.45)
        sh.add_color_stop_rgba(0, 1, 1, 1, 0.085)
        sh.add_color_stop_rgba(1, 1, 1, 1, 0.0)
        cr.set_source(sh)
        cr.paint()

        # one-off sheen sweeping across the panel as the card arrives
        sw = (self.enter_t - 0.10) / 0.62
        if 0.0 < sw < 1.0:
            sx = x0 - w * 0.45 + w * 1.9 * sw
            band = cairo.LinearGradient(sx - 110 * s, 0, sx + 110 * s, 0)
            band.add_color_stop_rgba(0, 1, 1, 1, 0.0)
            band.add_color_stop_rgba(0.5, 1, 1, 1, 0.075 * (1.0 - abs(sw - 0.5) * 1.2))
            band.add_color_stop_rgba(1, 1, 1, 1, 0.0)
            cr.save()
            cr.translate(sx, y0 + h / 2.0)
            cr.rotate(-0.30)
            cr.translate(-sx, -(y0 + h / 2.0))
            cr.set_source(band)
            cr.paint()
            cr.restore()

        # pointer spotlight - a warm accent that follows the mouse
        if self.pointer_a > 0.005:
            px, py = self.pointer
            sp = cairo.RadialGradient(px, py, 0, px, py, 210 * s)
            sp.add_color_stop_rgba(0, 1.0, 0.353, 0.212, 0.16 * self.pointer_a)
            sp.add_color_stop_rgba(1, 1.0, 0.353, 0.212, 0.0)
            cr.set_source(sp)
            cr.paint()
        cr.restore()

        # hairline edge + a brighter inner line along the top
        set_source(cr, HAIRLINE, 0.95)
        cr.set_line_width(1.0)
        rounded_path(cr, x0 + 0.5, y0 + 0.5, w - 1, h - 1, r)
        cr.stroke()
        set_source(cr, PAPER, 0.10)
        cr.set_line_width(1.0)
        cr.move_to(x0 + r, y0 + 1.5)
        cr.line_to(x0 + w - r, y0 + 1.5)
        cr.stroke()

    def _draw_head(self, cr, m, a):
        if a <= 0.01:
            return
        s = m["s"]
        cx = m["bleed"] + m["card_w"] / 2.0

        # accent pill
        pw, ph = 44 * s, 3.5 * s
        px = cx - pw / 2.0
        py = m["bleed"] + m["pill_y"]
        set_source(cr, SIGNAL, 0.20 * a)
        rounded_path(cr, px - 5 * s, py - 5 * s, pw + 10 * s, ph + 10 * s, (ph + 10 * s) / 2.0)
        cr.fill()
        set_source(cr, SIGNAL, a)
        rounded_path(cr, px, py, pw, ph, ph / 2.0)
        cr.fill()

        draw_text(cr, "ENTER PASSWORD", cx, m["bleed"] + m["title_y"], m["title_size"],
                  PAPER, family=DISPLAY_STACK, weight=Pango.Weight.BOLD,
                  align="center", alpha=0.94 * a, spacing=m["title_size"] * 0.26)

        # caps-lock chip
        if self.caps_a > 0.01:
            label = "CAPS LOCK"
            size = 9.5 * s
            tw, _ = measure_text(cr, label, size, FONT_MONO, spacing=size * 0.08)
            cw = tw + 20 * s
            ch = 19 * s
            x1 = m["bleed"] + m["card_w"] - m["pad"] - cw
            y1 = m["bleed"] + m["pill_y"] - 8 * s
            set_source(cr, SIGNAL, 0.14 * self.caps_a)
            rounded_path(cr, x1, y1, cw, ch, ch / 2.0)
            cr.fill()
            set_source(cr, SIGNAL, 0.55 * self.caps_a)
            cr.set_line_width(1.0)
            rounded_path(cr, x1 + 0.5, y1 + 0.5, cw - 1, ch - 1, (ch - 1) / 2.0)
            cr.stroke()
            draw_text(cr, label, x1 + cw / 2.0, y1 + ch / 2.0, size, SIGNAL,
                      family=FONT_MONO, align="center", valign="middle",
                      alpha=self.caps_a, spacing=size * 0.08)

    def _draw_field(self, cr, m, a, nudge_x, now):
        if a <= 0.01:
            return
        s = m["s"]
        fx = m["bleed"] + m["pad"] + nudge_x
        fy = m["bleed"] + m["field_y"]
        fw = m["inner_w"]
        fh = m["field_h"]
        r = 13 * s
        f = self.focus

        # focus glow
        if f > 0.01:
            for spread, al in ((13, 0.035), (8, 0.05), (4, 0.08)):
                set_source(cr, SIGNAL, al * f * a)
                rounded_path(cr, fx - spread, fy - spread, fw + 2 * spread, fh + 2 * spread,
                             r + spread)
                cr.fill()

        # field body
        cr.save()
        rounded_path(cr, fx, fy, fw, fh, r)
        cr.clip()
        set_source(cr, "#000000", 0.26 * a)          # recessed
        cr.rectangle(fx, fy, fw, fh)
        cr.fill()
        inner = cairo.LinearGradient(0, fy, 0, fy + fh)
        inner.add_color_stop_rgba(0, 1, 1, 1, 0.045)
        inner.add_color_stop_rgba(0.5, 1, 1, 1, 0.012)
        inner.add_color_stop_rgba(1, 1, 1, 1, 0.0)
        cr.set_source(inner)
        cr.rectangle(fx, fy, fw, fh)
        cr.fill()
        cr.restore()

        # border
        if self.success_t >= 0.0:
            set_source(cr, SUCCESS, 0.85 * a)
        elif f > 0.01:
            set_source_mix(cr, HAIRLINE, SIGNAL, f, alpha=0.88 * a)
        else:
            set_source(cr, HAIRLINE, a)
        cr.set_line_width(1.3)
        rounded_path(cr, fx + 0.65, fy + 0.65, fw - 1.3, fh - 1.3, r)
        cr.stroke()

        cx = fx + 20 * s

        # placeholder
        if self.ph > 0.01 and self.success_t < 0.0:
            draw_text(cr, "Password", cx + 8 * s, fy + fh / 2.0, 13.5 * s, PAPER3,
                      family=FONT_UI, align="left", valign="middle",
                      alpha=self.ph * 0.9 * a)

        # success check replaces the field contents
        if self.success_t >= 0.0:
            self._draw_check(cr, fx + fw / 2.0, fy + fh / 2.0, s, a)
            return

        # dots
        n = len(self.text)
        sp = self._dot_spacing(n)
        dot_r = DOT_R * s
        keep = []
        for d in self.dots:
            if d["dying"] is not None:
                if now - d["dying"] >= DOT_OUT_S:
                    continue
                pr = clamp((now - d["dying"]) / DOT_OUT_S)
                scale = alpha = 1.0 - ease_in_out(pr)
            else:
                pr = (now - d["born"]) / DOT_IN_S
                if pr < 0:
                    keep.append(d)
                    continue
                scale, alpha = ease_out_back(pr), clamp(pr * 3.0)
            keep.append(d)
            x = cx + d["idx"] * sp + dot_r
            y = fy + fh / 2.0

            # ripple ring for freshly born dots
            if d["dying"] is None:
                rp = (now - d["born"]) / RIPPLE_S
                if 0.0 <= rp < 1.0:
                    set_source(cr, SIGNAL, 0.30 * (1.0 - rp) * alpha)
                    cr.set_line_width(1.5 * s)
                    cr.arc(x, y, dot_r + 22 * s * rp, 0, 2 * math.pi)
                    cr.stroke()

            set_source(cr, PAPER, alpha * a)
            cr.arc(x, y, dot_r * max(scale, 0.0), 0, 2 * math.pi)
            cr.fill()
        self.dots = keep

        # caret
        if self.caret_on and self.focus > 0.05 and self.success_t < 0.0:
            cw_ = 2 * s
            ch_ = 17 * s
            cx_ = self.caret_x
            set_source(cr, SIGNAL, 0.9 * a * self.focus)
            rounded_path(cr, cx_ - cw_ / 2.0, fy + fh / 2.0 - ch_ / 2.0, cw_, ch_, cw_ / 2.0)
            cr.fill()

    def _draw_check(self, cr, cx, cy, s, a):
        """A tick that draws itself, wrapped in a ring."""
        p = clamp(self.success_t / 0.62)
        r = 13 * s
        set_source(cr, SUCCESS, 0.9 * a)
        cr.set_line_width(2 * s)
        cr.arc(cx, cy, r, 0, 2 * math.pi)
        cr.stroke()

        seg = clamp(p / 0.55)
        seg2 = clamp((p - 0.45) / 0.55)
        set_source(cr, SUCCESS, a)
        cr.set_line_width(2.4 * s)
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        cr.set_line_join(cairo.LINE_JOIN_ROUND)
        x0, y0 = cx - 6.5 * s, cy + 0.5 * s
        x1, y1 = cx - 2 * s, cy + 5 * s
        x2, y2 = cx + 7 * s, cy - 5.5 * s
        cr.move_to(x0, y0)
        cr.line_to(lerp(x0, x1, seg), lerp(y0, y1, seg))
        cr.stroke()
        if seg2 > 0:
            cr.move_to(x1, y1)
            cr.line_to(lerp(x1, x2, seg2), lerp(y1, y2, seg2))
            cr.stroke()

    def _draw_status(self, cr, m, a):
        if a <= 0.01:
            return
        if self.status_a <= 0.01 and not self.status_text:
            self._draw_hint(cr, m, a)
            return
        if self.status_a <= 0.05:
            self._draw_hint(cr, m, a)
        s = m["s"]
        cx = m["bleed"] + m["card_w"] / 2.0
        y = m["bleed"] + m["status_y"]
        alpha = self.status_a * a
        color = ERROR if self.status_err else PAPER2
        dy = (1.0 - self.status_a) * 8 * s

        if self.status_err:
            badge = 13 * s
            gap = 8 * s
            size = 12 * s
            self.status_text = ellipsize(cr, self.status_text, size, FONT_UI,
                                         m["inner_w"] - badge - gap - 8 * s)
            tw, _ = measure_text(cr, self.status_text, size, FONT_UI)
            group = badge + gap + tw
            gx = cx - group / 2.0
            bx = gx + badge / 2.0
            by = y + badge / 2.0
            set_source(cr, ERROR, 0.18 * alpha)
            cr.arc(bx, by, badge / 2.0, 0, 2 * math.pi)
            cr.fill()
            set_source(cr, ERROR, alpha)
            cr.set_line_width(1.2 * s)
            cr.arc(bx, by, badge / 2.0, 0, 2 * math.pi)
            cr.stroke()
            draw_text(cr, "!", bx, by, 9 * s, ERROR, family=FONT_UI,
                      weight=Pango.Weight.BOLD, align="center", valign="middle", alpha=alpha)
            draw_text(cr, self.status_text, gx + badge + gap, y + dy, size, color,
                      family=FONT_UI, align="left", valign="top", alpha=alpha)
        else:
            text = ellipsize(cr, self.status_text, 12 * s, FONT_UI, m["inner_w"] - 8 * s)
            draw_text(cr, text, cx, y + dy, 12 * s, color,
                      family=FONT_UI, align="center", valign="top", alpha=alpha)

    def _draw_hint(self, cr, m, a):
        """Idle hint, so the slot below the field never looks empty."""
        if self.hint_a <= 0.01:
            return
        s = m["s"]
        cx = m["bleed"] + m["card_w"] / 2.0
        y = m["bleed"] + m["status_y"]
        draw_text(cr, "PRESS ENTER TO UNLOCK", cx, y, 10 * s, PAPER3,
                  family=FONT_MONO, align="center", valign="top",
                  alpha=0.72 * self.hint_a * a, spacing=10 * s * 0.18)

    def _draw_button(self, cr, m, a):
        if a <= 0.01:
            return
        s = m["s"]
        bw, bh = m["btn_w"], m["btn_h"]
        bx = m["bleed"] + m["card_w"] / 2.0 - bw / 2.0
        by = m["bleed"] + m["btn_y"]
        hover, press = self.hover, self.press
        lift = (1.0 - press) * 2.0 * s * hover
        cx = m["bleed"] + m["card_w"] / 2.0
        cy = by + bh / 2.0 - lift

        ok = self.success_t >= 0.0
        if ok:
            fill, label, fg = SUCCESS, "UNLOCKED", SURFACE
        elif self.busy:
            fill, label, fg = DIAL, "VERIFYING", PAPER2
        else:
            fill, label, fg = SIGNAL, "UNLOCK", SURFACE

        # glow
        if hover > 0.01 and not self.busy and not ok:
            for spread, al in ((14, 0.05), (9, 0.07), (4, 0.10)):
                set_source(cr, SIGNAL, al * hover)
                rounded_path(cr, bx - spread, by - spread - lift, bw + 2 * spread,
                             bh + 2 * spread, (bh + 2 * spread) / 2.0)
                cr.fill()

        # pill
        if not self.busy and not ok:
            set_source_mix(cr, SIGNAL, SIGNAL_HI, hover, alpha=a)
        else:
            set_source(cr, fill, a)
        rounded_path(cr, bx, by - lift, bw, bh, bh / 2.0)
        cr.fill()

        # press: squeeze the pill a touch
        if press > 0.01:
            set_source(cr, "#000000", 0.12 * press)
            rounded_path(cr, bx, by - lift, bw, bh, bh / 2.0)
            cr.fill()

        # label
        size = 12.5 * s
        tw, _ = measure_text(cr, label, size, FONT_UI, Pango.Weight.BOLD, spacing=size * 0.16)
        off = 0.0
        if self.busy:
            off = 11 * s          # make room for the spinner
        draw_text(cr, label, cx + off, cy, size, fg, family=FONT_UI,
                  weight=Pango.Weight.BOLD, align="center", valign="middle",
                  alpha=a, spacing=size * 0.16)

        if self.busy and not ok:
            sr = 6.5 * s
            sx = cx - tw / 2.0 - 11 * s - sr
            sy = cy
            set_source(cr, PAPER3, 0.35 * a)
            cr.set_line_width(2 * s)
            cr.set_line_cap(cairo.LINE_CAP_ROUND)
            cr.arc(sx, sy, sr, 0, 2 * math.pi)
            cr.stroke()
            set_source(cr, SIGNAL, a)
            cr.arc(sx, sy, sr, self.spin, self.spin + 1.9)
            cr.stroke()


# ─────────────────────────────────────────────────────────────────────────────
# 6. Unlock UI, input grab & main loop
# ─────────────────────────────────────────────────────────────────────────────

def prompt():
    return UI.get("prompt")


def update_caps(*_):
    km = Gdk.Keymap.get_for_display(Gdk.Display.get_default())
    p = prompt()
    if p is not None:
        p.set_caps(bool(km.get_caps_lock_state()))
    return False


def submit(*_):
    if UI["busy"] or UI["phase"] == "out":
        return
    pw = UI["entry"].get_text()
    p = prompt()
    if not pw:
        if p is not None:
            p.nudge()
        return
    UI["busy"] = True
    if p is not None:
        p.set_busy(True)
        p.set_status("", error=False)
    threading.Thread(target=_auth_worker, args=(pw,), daemon=True).start()


def _auth_worker(password):
    ok, err = pam_auth(USER, password)       # may block for seconds (pam_faildelay)
    GLib.idle_add(auth_done, ok, err)        # hop back to the GTK thread


def auth_done(ok, err):
    UI["entry"].set_text("")
    p = prompt()
    if ok:
        if p is not None:
            p.set_status("", error=False)
            p.succeed()
        # let the success animation breathe before the screen clears
        GLib.timeout_add(480, begin_unlock_fade)  # leave busy=True: ignore input
    else:
        UI["busy"] = False
        if p is not None:
            p.set_busy(False)
            p.set_status(err or "Authentication failed", error=True)
            p.shake()
        UI["entry"].grab_focus()
    return False                             # run this idle callback once


def now_s():
    return time.monotonic() - T0


def update_fade(now):
    """Advance the in -> idle -> out state machine; sets UI['fade'] in 0..1."""
    phase = UI["phase"]
    if phase == "in":
        k = (now - UI["phase_t0"]) / FADE_IN_S
        UI["fade"] = ease_out_cubic(k)
        if k >= 1.0:
            UI["phase"], UI["fade"] = "idle", 1.0
    elif phase == "out":
        k = (now - UI["phase_t0"]) / FADE_OUT_S
        UI["fade"] = 1.0 - ease_in_out(k)
        if k >= 1.0:
            UI["fade"] = 0.0
            quit_lock(0)


def begin_unlock_fade():
    UI["phase"], UI["phase_t0"] = "out", now_s()


def release_grab():
    if UI.get("grabbed"):
        Gdk.Display.get_default().get_default_seat().ungrab()
        UI["grabbed"] = False


def quit_lock(code=0):
    """Single exit path: record the code, drop the grab, stop the main loop."""
    global EXIT_CODE
    if UI["closing"]:
        return
    UI["closing"] = True
    EXIT_CODE = code
    release_grab()
    Gtk.main_quit()


def try_grab(retries=10, pump=True):
    """Grab keyboard + pointer on the primary window. X can briefly refuse
    (window not viewable yet, another client holding a grab), so retry."""
    gdk_win = UI["primary_win"].get_window()
    if gdk_win is None:
        return False
    seat = Gdk.Display.get_default().get_default_seat()
    status = None
    for _ in range(retries):
        if pump:
            while Gtk.events_pending():
                Gtk.main_iteration()
        status = seat.grab(gdk_win, Gdk.SeatCapabilities.ALL, True, None, None, None, None)
        if status == Gdk.GrabStatus.SUCCESS:
            UI["grabbed"] = True
            return True
        time.sleep(0.05)
    print("ricelock: input grab failed (%s)" % status, file=sys.stderr)
    return False


def on_grab_broken(widget, event):
    """Someone stole the grab. Try to get it back; if we can't, bail out with a
    non-zero code so the wrapper can start i3lock instead."""
    if not UI["closing"] and not NO_GRAB:
        UI["grabbed"] = False
        if not try_grab(retries=5, pump=False):
            quit_lock(1)
    return False


def on_key_press(widget, event):
    if event.keyval == Gdk.KEY_Escape:
        if PREVIEW:
            quit_lock(0)
        else:
            UI["entry"].set_text("")
        return True
    GLib.idle_add(update_caps)               # caps state is updated after the key is processed
    return False


FRAME_T = 0.0
BG_T = 0.0


def pump(now):
    """Advance every animation by the elapsed time and repaint what moved."""
    global FRAME_T, BG_T
    dt = now - FRAME_T if FRAME_T else 1.0 / 60.0
    FRAME_T = now
    dt = min(dt, 0.1)

    update_fade(now_s())
    if UI["closing"]:
        return

    p = prompt()
    if p is not None:
        p.advance(dt, now)
        if p.needs_paint():
            p.area.queue_draw()

    card_ov = UI.get("card_ov")
    if card_ov is not None:
        card_ov.set_opacity(ease_out_cubic(UI["fade"]))

    # The wallpaper only drifts, so 30fps is smooth enough - but it must
    # never fall back to the 5fps of the old timeout loop.
    if UI["phase"] != "idle" or now - BG_T >= 0.033:
        BG_T = now
        for st in STATES:
            st["area"].queue_draw()


def on_frame(widget, clock):
    """The heartbeat of the whole lock screen: the window's frame clock.

    The window fade, the wallpaper drift, the caret blink and every card
    animation advance from here, at the display refresh rate. Driving them
    from separate timers is what made the motion look stepped."""
    if UI["closing"]:
        return GLib.SOURCE_REMOVE
    pump(time.monotonic())
    return GLib.SOURCE_CONTINUE


def on_watchdog():
    """Safety net: if the frame clock ever stalls (it can, on a bare X
    server with an override-redirect window), keep the motion alive."""
    if UI["closing"]:
        return GLib.SOURCE_REMOVE
    now = time.monotonic()
    if now - FRAME_T > 0.1:
        pump(now)
    return GLib.SOURCE_CONTINUE


def place_card(w, h):
    """Scale and position the card for a monitor of the given size."""
    p = prompt()
    if p is None:
        return
    p.set_viewport(w, h)
    ov = UI.get("card_ov")
    if ov is not None:
        ov.set_margin_top(int(p.m["card_top"] - p.m["bleed"]))


def on_configure(widget, event):
    place_card(event.width, event.height)
    return False


def make_window(geo, state, primary):
    if PREVIEW:
        w, h = 1280, 720
        win = Gtk.Window(type=Gtk.WindowType.TOPLEVEL)
        win.set_title("ricelock preview")
        win.set_default_size(w, h)
        win.set_position(Gtk.WindowPosition.CENTER)
    else:
        w, h = geo.width, geo.height
        win = Gtk.Window(type=Gtk.WindowType.POPUP if OVERRIDE_REDIRECT else Gtk.WindowType.TOPLEVEL)
        win.set_decorated(False)
        win.set_keep_above(True)
        win.set_skip_taskbar_hint(True)
        win.set_default_size(w, h)
        win.move(geo.x, geo.y)
        if not OVERRIDE_REDIRECT:
            win.fullscreen()

    area = Gtk.DrawingArea()
    area.connect("draw", make_draw(state, primary))
    state["area"] = area
    # Build the blurred wallpaper + vignette up front: doing it lazily inside
    # the first paint costs ~100ms and shows up as a hitch on the fade-in.
    init_resources(state, w, h)

    overlay = Gtk.Overlay()
    overlay.add(area)
    if primary:
        p = Prompt()
        card = p.build()
        card.set_halign(Gtk.Align.CENTER)
        card.set_valign(Gtk.Align.START)
        overlay.add_overlay(card)
        UI.update(prompt=p, card_ov=card, entry=p.entry)
        place_card(w, h)
        win.connect("key-press-event", on_key_press)
        win.connect("key-release-event", update_caps)
        win.connect("grab-broken-event", on_grab_broken)
        UI["primary_win"] = win
    win.add(overlay)
    win.connect("configure-event", on_configure)
    win.connect("destroy", lambda *_: quit_lock(0) if PREVIEW else None)
    return win


def main():
    display = Gdk.Display.get_default()
    if display is None:
        print("ricelock: no display", file=sys.stderr)
        return 2

    install_css()
    captures = capture_monitors(display)     # must happen before any window is shown

    n = display.get_n_monitors()
    primary_idx = next((i for i in range(n) if display.get_monitor(i).is_primary()), 0)
    indices = [primary_idx] if PREVIEW else list(range(n))

    for i in indices:
        geo = display.get_monitor(i).get_geometry()
        state = {"capture": captures[i], "size": None}
        STATES.append(state)
        WINDOWS.append(make_window(geo, state, primary=(i == primary_idx)))

    for win in WINDOWS:
        win.show_all()
    while Gtk.events_pending():
        Gtk.main_iteration()
    p = prompt()
    if p is not None:
        p.kick()

    if not NO_GRAB and not try_grab():
        for win in WINDOWS:
            win.destroy()
        return 1                             # wrapper: ricelock.py || i3lock

    UI["entry"].grab_focus()
    update_caps()
    UI["phase"], UI["phase_t0"] = "in", now_s()
    UI["primary_win"].add_tick_callback(on_frame)
    GLib.timeout_add(33, on_watchdog)
    Gtk.main()

    for win in WINDOWS:
        win.destroy()
    return EXIT_CODE


if __name__ == "__main__":
    sys.exit(main())
