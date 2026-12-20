#!/usr/bin/env python3
"""Draws the whole EMU16 circuit as a breadboard build (hardware/breadboard/emu16_breadboard.html).

The DevKits, the TFT, the amplifier, the microSD module, the FM5324 powerbank board and the 18650 holder sit off the breadboards and
are wired to them, as on the original breadboard prototype. Everything else is on two breadboards.

Every hole, strip, rail, part leg and wire is modelled, and the resulting connectivity is compared with
the netlist KiCad exports from the schematic (emu16.net). The page is written only if they match.
Usage: python gen_breadboard.py
"""
import html
import json
import os
import sys
from collections import defaultdict

sys.path.insert(0, os.path.dirname(__file__))
from sexp import find, find_all, parse  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
NETLIST = os.path.join(HERE, "..", "emu16", "emu16.net")
OUT = os.path.join(HERE, "..", "breadboard", "emu16_breadboard.html")

P = 11.0          # hole pitch in px (2.54 mm)
W, H = 1500, 960  # canvas
# Schematic parts that the breadboard build replaces by direct wires (the two JST connectors) or leaves
# out (the 1x04 test header: probe the strips directly).
#
# Also left out: D3 (the 1N5822's leads are too thick for a breadboard), JP2-JP6 (solder jumpers that
# stand in for U3 on the PCB; on a breadboard you would simply move wires) and C7, which is soldered
# straight onto the powerbank board's B+ and B- pads: behind the breadboard's contacts it would not help.
# R18 is a footprint that is not fitted.
NOT_ON_BREADBOARD = {"J3", "J4", "J5", "D3", "C7", "JP2", "JP3", "JP4", "JP5", "JP6", "R18"}


# ── connectivity model ───────────────────────────────────────────────────────────────────────────
class DSU:
    def __init__(self):
        self.p = {}

    def find(self, a):
        self.p.setdefault(a, a)
        while self.p[a] != a:
            self.p[a] = self.p[self.p[a]]
            a = self.p[a]
        return a

    def union(self, a, b):
        self.p[self.find(a)] = self.find(b)


dsu = DSU()
svg = []          # drawing, in paint order
wires = []        # (a, b, net, kind, label) for the build list


class Point:
    def __init__(self, x, y, node, label):
        self.x, self.y, self.node, self.label = x, y, node, label


# ── breadboards ──────────────────────────────────────────────────────────────────────────────────
ROWS_TOP = "abcde"
ROWS_BOT = "fghij"
ROW_OFF = {r: i for i, r in enumerate("abcde")}
ROW_OFF.update({r: 7 + i for i, r in enumerate("fghij")})


class Breadboard:
    """A solderless breadboard: columns 1..n; a-e and f-j are 5-hole strips per column; two rails on each
    side. Rails: top outer '+', top inner '-', bottom inner '-', bottom outer '+'."""

    def __init__(self, name, x0, y0, ncols, rail_names):
        self.name, self.x0, self.y0, self.n = name, x0, y0, ncols
        self.rail_names = rail_names    # {'to': '+3V3', 'ti': 'GND', 'bi': 'GND', 'bo': '+3V3'} (labels only)
        self.ya = y0 + 14 + 3.5 * P
        self.rail_y = {"to": y0 + 14, "ti": y0 + 14 + P, "bi": self.ya + 13.5 * P, "bo": self.ya + 14.5 * P}
        self.w = 24 + (ncols - 1) * P + 24
        self.h = self.rail_y["bo"] - y0 + 14
        self.used = set()

    def cx(self, col):
        return self.x0 + 24 + (col - 1) * P

    def hole(self, row, col):
        assert 1 <= col <= self.n and row in ROW_OFF, (row, col)
        key = (row, col)
        assert key not in self.used, f"{self.name} hole {row}{col} used twice"
        self.used.add(key)
        half = "T" if row in ROWS_TOP else "B"
        return Point(self.cx(col), self.ya + ROW_OFF[row] * P, (self.name, half, col), f"{self.name}:{row}{col}")

    def rail(self, which, col):
        key = (which, col)
        assert key not in self.used, f"{self.name} rail {which}{col} used twice"
        self.used.add(key)
        return Point(self.cx(col), self.rail_y[which], (self.name, "rail", which),
                     f"{self.name}:{self.rail_names[which]} rail ({col})")

    def draw(self):
        x0, y0 = self.x0, self.y0
        out = [f'<g class="bb"><rect x="{x0}" y="{y0}" width="{self.w}" height="{self.h}" rx="6" class="bb-body"/>',
               f'<rect x="{x0 + 6}" y="{self.ya + 4.6 * P:.1f}" width="{self.w - 12}" height="{1.8 * P:.1f}" class="bb-gap"/>',
               f'<text x="{x0 + 8}" y="{y0 + self.h + 16:.1f}" class="bb-name">{html.escape(self.name)}</text>']
        for which, col in (("to", "plus"), ("ti", "minus"), ("bi", "minus"), ("bo", "plus")):
            y = self.rail_y[which]
            off = -0.55 * P if which in ("to", "bi") else 0.55 * P
            out.append(f'<line x1="{x0 + 14}" y1="{y + off:.1f}" x2="{x0 + self.w - 14}" y2="{y + off:.1f}" class="rail-{col}"/>')
            out.append(f'<text x="{x0 + 4}" y="{y + 3:.1f}" class="rail-lbl">{"+" if col == "plus" else "−"}</text>')
            for c in range(1, self.n + 1):
                if (c - 1) % 6 == 5:
                    continue
                out.append(f'<rect x="{self.cx(c) - 1.7:.1f}" y="{y - 1.7:.1f}" width="3.4" height="3.4" class="hole"/>')
        for r in "abcdefghij":
            y = self.ya + ROW_OFF[r] * P
            out.append(f'<text x="{x0 + 10}" y="{y + 3:.1f}" class="row-lbl">{r}</text>')
            for c in range(1, self.n + 1):
                out.append(f'<rect x="{self.cx(c) - 1.7:.1f}" y="{y - 1.7:.1f}" width="3.4" height="3.4" class="hole"/>')
        for c in range(1, self.n + 1):
            if c == 1 or c % 5 == 0:
                out.append(f'<text x="{self.cx(c):.1f}" y="{self.ya - 0.9 * P:.1f}" class="col-lbl">{c}</text>')
                out.append(f'<text x="{self.cx(c):.1f}" y="{self.ya + 12.2 * P:.1f}" class="col-lbl">{c}</text>')
        out.append("</g>")
        return "".join(out)


# ── off-board modules ────────────────────────────────────────────────────────────────────────────
class Module:
    def __init__(self, ref, title, x, y, w, h, cls, title_dy=16):
        self.ref, self.title, self.x, self.y, self.w, self.h, self.cls = ref, title, x, y, w, h, cls
        self.title_dy = title_dy
        self.pins = {}
        self.extra = []

    def pin(self, num, name, x, y, side):
        self.pins[str(num)] = (x, y, name, side)

    def pt(self, num):
        x, y, name, side = self.pins[str(num)]
        return Point(x, y, ("PIN", self.ref, str(num)), f"{self.ref} {name}")

    def draw(self):
        out = [f'<g class="mod {self.cls}" data-ref="{self.ref}"><rect x="{self.x}" y="{self.y}" width="{self.w}" height="{self.h}" rx="5" class="mod-body"/>']
        out += self.extra
        out.append(f'<text x="{self.x + self.w / 2:.1f}" y="{self.y + self.title_dy}" class="mod-title">{html.escape(self.title)}</text>')
        for num, (x, y, name, side) in self.pins.items():
            out.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="3.3" class="pin"/>')
            if side == "L":
                out.append(f'<text x="{x + 7:.1f}" y="{y + 3:.1f}" class="pin-lbl">{html.escape(name)}</text>')
            elif side == "R":
                out.append(f'<text x="{x - 7:.1f}" y="{y + 3:.1f}" class="pin-lbl" text-anchor="end">{html.escape(name)}</text>')
            elif side == "T":
                out.append(f'<text x="{x:.1f}" y="{y + 15:.1f}" class="pin-lbl" text-anchor="middle">{html.escape(name)}</text>')
            elif side == "B":
                out.append(f'<text x="{x:.1f}" y="{y - 7:.1f}" class="pin-lbl pin-v" transform="rotate(-90 {x:.1f} {y - 7:.1f})">{html.escape(name)}</text>')
        out.append("</g>")
        return "".join(out)


J1_ORDER = ["3V3", "3V3", "RST", "IO4", "IO5", "IO6", "IO7", "IO15", "IO16", "IO17", "IO18", "IO8", "IO3",
            "IO46", "IO9", "IO10", "IO11", "IO12", "IO13", "IO14", "5V", "GND"]
J3_ORDER = ["GND", "TX", "RX", "IO1", "IO2", "IO42", "IO41", "IO40", "IO39", "IO38", "IO37", "IO36", "IO35",
            "IO0", "IO45", "IO48", "IO47", "IO21", "IO20", "IO19", "GND", "GND"]


def devkit(ref, title, x, y, usb_top):
    """DevKitC-1 seen from the top. usb_top=False: USB at the bottom, J1 on the left (Espressif's view).
    usb_top=True: rotated 180 deg, J1 on the right, pin 1 at the bottom."""
    w, h = 10 * P + 34, 26 * P
    m = Module(ref, title, x, y, w, h, "devkit")
    lx, rx = x + 17, x + 17 + 10 * P
    top = y + 2.2 * P
    for i in range(22):
        if usb_top:
            m.pin(i + 1, J1_ORDER[i], rx, top + (21 - i) * P, "R")
            m.pin(23 + i, J3_ORDER[i], lx, top + (21 - i) * P, "L")
        else:
            m.pin(i + 1, J1_ORDER[i], lx, top + i * P, "L")
            m.pin(23 + i, J3_ORDER[i], rx, top + i * P, "R")
    # On the DevKit itself both 3V3 pins are one net and all four GND pins are one net.
    for a, b in ((1, 2), (22, 23), (22, 43), (22, 44)):
        dsu.union(("PIN", ref, str(a)), ("PIN", ref, str(b)))
    uy = y - 4 if usb_top else y + h - 8
    m.extra.append(f'<rect x="{x + w / 2 - 14:.1f}" y="{uy:.1f}" width="28" height="12" rx="2" class="usb"/>')
    ay = y + h - 2.0 * P if usb_top else y + 1.0 * P
    m.extra.append(f'<rect x="{x + w / 2 - 22:.1f}" y="{ay - 2:.1f}" width="44" height="{0.9 * P + 4:.1f}" class="ant"/>')
    m.extra.append(f'<rect x="{x + w / 2 - 26:.1f}" y="{y + h / 2 - 30:.1f}" width="52" height="44" rx="2" class="can"/>')
    m.extra.append(f'<text x="{x + w / 2:.1f}" y="{y + h / 2 - 4:.1f}" class="can-lbl">ESP32-S3</text>')
    return m


def header_module(ref, title, x, y, w, h, names, cls):
    """A module with a single row of header pins along its bottom edge."""
    m = Module(ref, title, x, y, w, h, cls)
    n = len(names)
    x0 = x + w / 2 - (n - 1) * P / 2
    for i, nm in enumerate(names):
        m.pin(i + 1, nm, x0 + i * P, y + h - 8, "B")
    return m


# ── parts placed on a breadboard ─────────────────────────────────────────────────────────────────
def leg(ref, num, p):
    dsu.union(("PIN", ref, str(num)), p.node)
    return p


RES_BANDS = {"33": ["#e87d1e", "#e87d1e", "#111"], "10k": ["#7a4a1c", "#111", "#e87d1e"], "1k": ["#7a4a1c", "#111", "#d32f2f"],
             "100k": ["#7a4a1c", "#111", "#f2c21b"], "470k": ["#f2c21b", "#7e57c2", "#f2c21b"]}


def resistor(ref, value, p1, p2):
    leg(ref, 1, p1)
    leg(ref, 2, p2)
    mx, my = (p1.x + p2.x) / 2, (p1.y + p2.y) / 2
    vertical = abs(p2.y - p1.y) >= abs(p2.x - p1.x)
    bw, bh = (5.5, 15) if vertical else (15, 5.5)
    out = [f'<g class="part" data-ref="{ref}"><line x1="{p1.x:.1f}" y1="{p1.y:.1f}" x2="{p2.x:.1f}" y2="{p2.y:.1f}" class="lead"/>',
           f'<rect x="{mx - bw / 2:.1f}" y="{my - bh / 2:.1f}" width="{bw}" height="{bh}" rx="2.4" class="res-body"/>']
    for i, col in enumerate(RES_BANDS[value]):
        o = -4 + i * 3
        if vertical:
            out.append(f'<rect x="{mx - bw / 2:.1f}" y="{my + o - 0.8:.1f}" width="{bw}" height="1.6" fill="{col}"/>')
        else:
            out.append(f'<rect x="{mx + o - 0.8:.1f}" y="{my - bh / 2:.1f}" width="1.6" height="{bh}" fill="{col}"/>')
    lx, ly = (mx + 6, my + 3) if vertical else (mx, my - 5)
    anchor = "start" if vertical else "middle"
    out.append(f'<text x="{lx:.1f}" y="{ly:.1f}" class="part-lbl" text-anchor="{anchor}">{ref}</text></g>')
    svg.append("".join(out))


def capacitor(ref, value, p_plus, p_minus, kind):
    leg(ref, 1, p_plus)
    leg(ref, 2, p_minus)
    mx, my = (p_plus.x + p_minus.x) / 2, (p_plus.y + p_minus.y) / 2
    out = [f'<g class="part" data-ref="{ref}"><line x1="{p_plus.x:.1f}" y1="{p_plus.y:.1f}" x2="{p_minus.x:.1f}" y2="{p_minus.y:.1f}" class="lead"/>']
    if kind == "ceramic":
        out.append(f'<ellipse cx="{mx:.1f}" cy="{my:.1f}" rx="5" ry="3.6" class="cap-cer"/>')
        out.append(f'<text x="{mx + 7:.1f}" y="{my + 3:.1f}" class="part-lbl">{ref} {value}</text>')
    else:
        r = 9.5 if value == "470u" else 5.2
        out.append(f'<circle cx="{mx:.1f}" cy="{my:.1f}" r="{r}" class="cap-el"/>')
        out.append(f'<path d="M {mx - r * 0.7:.1f} {my + r * 0.7:.1f} A {r} {r} 0 0 0 {mx + r * 0.7:.1f} {my + r * 0.7:.1f}" class="cap-stripe"/>')
        out.append(f'<text x="{mx:.1f}" y="{my - r - 2:.1f}" class="part-lbl" text-anchor="middle">{ref} {value}</text>')
    out.append("</g>")
    svg.append("".join(out))


def diode(ref, p_anode, p_cathode):
    leg(ref, 2, p_anode)     # Device:D_Schottky: pin 1 = K, pin 2 = A
    leg(ref, 1, p_cathode)
    mx, my = (p_anode.x + p_cathode.x) / 2, (p_anode.y + p_cathode.y) / 2
    svg.append(f'<g class="part" data-ref="{ref}"><line x1="{p_anode.x:.1f}" y1="{p_anode.y:.1f}" x2="{p_cathode.x:.1f}" y2="{p_cathode.y:.1f}" class="lead"/>'
               f'<rect x="{mx - 10:.1f}" y="{my - 3.2:.1f}" width="20" height="6.4" rx="1.5" class="diode"/>'
               f'<rect x="{mx + 5:.1f}" y="{my - 3.2:.1f}" width="2.4" height="6.4" class="diode-band"/>'
               f'<text x="{mx:.1f}" y="{my - 6:.1f}" class="part-lbl" text-anchor="middle">{ref}</text></g>')


def button(ref, label, p1, p2):
    leg(ref, 1, p1)          # pin 1 -> the GPIO side, pin 2 -> GND (as in the schematic)
    leg(ref, 2, p2)
    mx, my = (p1.x + p2.x) / 2, (p1.y + p2.y) / 2
    svg.append(f'<g class="part" data-ref="{ref}"><rect x="{mx - 12:.1f}" y="{my - 12:.1f}" width="24" height="24" rx="2" class="btn-body"/>'
               f'<circle cx="{mx:.1f}" cy="{my:.1f}" r="7" class="btn-cap"/>'
               f'<circle cx="{p1.x:.1f}" cy="{p1.y:.1f}" r="2.2" class="leg-dot"/><circle cx="{p2.x:.1f}" cy="{p2.y:.1f}" r="2.2" class="leg-dot"/>'
               f'<text x="{mx:.1f}" y="{my + 24:.1f}" class="part-lbl" text-anchor="middle">{ref} {label}</text></g>')


def ptc(ref, p1, p2):
    """Radial polyfuse; its legs (10.2 mm apart) are bent in to two columns."""
    leg(ref, 1, p1)
    leg(ref, 2, p2)
    mx, my = (p1.x + p2.x) / 2, (p1.y + p2.y) / 2
    svg.append(f'<g class="part" data-ref="{ref}"><line x1="{p1.x:.1f}" y1="{p1.y:.1f}" x2="{p2.x:.1f}" y2="{p2.y:.1f}" class="lead"/>'
               f'<ellipse cx="{mx:.1f}" cy="{my:.1f}" rx="8" ry="4" class="ptc"/>'
               f'<text x="{mx:.1f}" y="{my - 6:.1f}" class="part-lbl" text-anchor="middle">{ref} PTC</text></g>')


def link_jumper(ref, p1, p2):
    """A two-pin jumper from the schematic, built as a wire that is fitted or left out."""
    leg(ref, 1, p1)
    leg(ref, 2, p2)
    d = wire_path(p1, p2, "jumper", 14)
    mx, my = (p1.x + p2.x) / 2, (p1.y + p2.y) / 2
    svg.append(f'<g class="part" data-ref="{ref}"><path d="{d}" class="opt-wire"/>'
               f'<circle cx="{p1.x:.1f}" cy="{p1.y:.1f}" r="2.3" class="opt-end"/><circle cx="{p2.x:.1f}" cy="{p2.y:.1f}" r="2.3" class="opt-end"/>'
               f'<text x="{mx + 8:.1f}" y="{my - 12:.1f}" class="part-lbl">{ref} (optional)</text></g>')


def dip(ref, value, pins_top, pins_bot, c_lo, c_hi, bb, notch_right, rows=("e", "f")):
    """pins_top/pins_bot: {pin number: column} for the legs in the two rows. rows=("e", "f") is a 0.3 inch
    part across the channel; ("c", "g") is a 0.6 inch one, which also covers rows d, e and f."""
    for num, col in pins_top.items():
        leg(ref, num, bb.hole(rows[0], col))
    for num, col in pins_bot.items():
        leg(ref, num, bb.hole(rows[1], col))
    x0, x1 = bb.cx(c_lo) - 0.45 * P, bb.cx(c_hi) + 0.45 * P
    y0, y1 = bb.ya + (ROW_OFF[rows[0]] + 0.3) * P, bb.ya + (ROW_OFF[rows[1]] - 0.3) * P
    nx = x1 if notch_right else x0
    out = [f'<g class="part" data-ref="{ref}"><rect x="{x0:.1f}" y="{y0:.1f}" width="{x1 - x0:.1f}" height="{y1 - y0:.1f}" rx="1.5" class="dip"/>',
           f'<circle cx="{nx:.1f}" cy="{(y0 + y1) / 2:.1f}" r="3" class="dip-notch"/>',
           f'<text x="{(x0 + x1) / 2:.1f}" y="{(y0 + y1) / 2 + 3:.1f}" class="dip-lbl">{value}</text>']
    pin1_top = 1 in pins_top
    p1col = (pins_top if pin1_top else pins_bot)[1]
    out.append(f'<circle cx="{bb.cx(p1col):.1f}" cy="{(y0 + 4 if pin1_top else y1 - 4):.1f}" r="1.6" class="dip-dot"/>')
    out.append("</g>")
    svg.append("".join(out))


def regulator(ref, bb, cols):
    """LD1117V33 in TO-220, legs 1 GND, 2 VO, 3 VI from left to right, metal tab behind (towards row a)."""
    for num, col in zip((1, 2, 3), cols):
        leg(ref, num, bb.hole("e", col))
    x0, x1 = bb.cx(cols[0]) - 0.8 * P, bb.cx(cols[-1]) + 0.8 * P
    yb = bb.ya + 3.4 * P
    svg.append(f'<g class="part" data-ref="{ref}"><rect x="{x0:.1f}" y="{yb - 18:.1f}" width="{x1 - x0:.1f}" height="9" class="tab"/>'
               f'<rect x="{x0:.1f}" y="{yb - 10:.1f}" width="{x1 - x0:.1f}" height="12" class="to220"/>'
               + "".join(f'<line x1="{bb.cx(c):.1f}" y1="{yb + 2:.1f}" x2="{bb.cx(c):.1f}" y2="{bb.ya + 4 * P:.1f}" class="lead"/>' for c in cols) +
               f'<text x="{(x0 + x1) / 2:.1f}" y="{yb - 21:.1f}" class="part-lbl" text-anchor="middle">{ref} LD1117V33 (GND VO VI)</text></g>')


def slide_switch(ref, bb, cols):
    for num, col in zip((1, 2, 3), cols):
        leg(ref, num, bb.hole("e", col))
    x0, x1 = bb.cx(cols[0]) - 0.7 * P, bb.cx(cols[-1]) + 0.7 * P
    yb = bb.ya + 4 * P
    svg.append(f'<g class="part" data-ref="{ref}"><rect x="{x0:.1f}" y="{yb - 13:.1f}" width="{x1 - x0:.1f}" height="11" rx="1.5" class="sw-body"/>'
               f'<rect x="{bb.cx(cols[0]) - 3:.1f}" y="{yb - 18:.1f}" width="7" height="8" rx="1" class="sw-knob"/>'
               f'<text x="{(x0 + x1) / 2:.1f}" y="{yb - 21:.1f}" class="part-lbl" text-anchor="middle">{ref}</text></g>')


def sot23(ref, value, bb, cols):
    """A SOT-23 part soldered on a small SOT-23 to DIP adapter; legs 1, 2, 3 in row e."""
    for num, col in zip((1, 2, 3), cols):
        leg(ref, num, bb.hole("e", col))
    x0, x1 = bb.cx(cols[0]) - 0.7 * P, bb.cx(cols[-1]) + 0.7 * P
    yb = bb.ya + 4 * P
    svg.append(f'<g class="part" data-ref="{ref}"><rect x="{x0:.1f}" y="{yb - 16:.1f}" width="{x1 - x0:.1f}" height="14" rx="1.5" class="adapter"/>'
               f'<rect x="{(x0 + x1) / 2 - 5:.1f}" y="{yb - 12:.1f}" width="10" height="6" class="sot"/>'
               f'<text x="{(x0 + x1) / 2:.1f}" y="{yb - 21:.1f}" class="part-lbl" text-anchor="middle">{ref} {value}</text></g>')


# ── wires ────────────────────────────────────────────────────────────────────────────────────────
def wire(a, b, net, kind="wire", bend=None, label=None):
    dsu.union(a.node, b.node)
    wires.append((a, b, net, kind, label))


def wire_path(a, b, kind, bend):
    if kind == "jumper":
        dx, dy = b.x - a.x, b.y - a.y
        length = max((dx * dx + dy * dy) ** 0.5, 1)
        k = bend if bend is not None else min(0.35 * length, 26)
        nx, ny = -dy / length, dx / length
        if ny > 0 or (ny == 0 and nx > 0):
            nx, ny = -nx, -ny
        cx, cy = (a.x + b.x) / 2 + nx * k, (a.y + b.y) / 2 + ny * k
        return f"M {a.x:.1f} {a.y:.1f} Q {cx:.1f} {cy:.1f} {b.x:.1f} {b.y:.1f}"
    dy = b.y - a.y
    s = bend if bend is not None else max(40.0, abs(dy) * 0.45)
    s = s if dy >= 0 else -s
    return f"M {a.x:.1f} {a.y:.1f} C {a.x:.1f} {a.y + s:.1f} {b.x:.1f} {b.y - s:.1f} {b.x:.1f} {b.y:.1f}"


NET_COLOR = [
    ("GND", "#3c4043"), ("+3V3_AUD", "#c2185b"), ("+3V3", "#d93025"), ("U2_3V3", "#ec6fa8"),
    ("SD_", "#00838f"), ("+5V", "#f08c00"), ("5V_IN", "#f08c00"), ("PWR_GATE", "#a0522d"), ("BAT_SENSE", "#9c7a00"), ("BAT+", "#e2b100"),
    ("GATE_OE", "#e65100"), ("PPU_EN", "#6d4c41"), ("U2_ID", "#5d4037"),
    ("U1_IO", "#1e88e5"), ("WIRE_", "#00897b"), ("GATE_", "#7e57c2"), ("TFT_", "#3949ab"),
    ("I2S_", "#8e24aa"), ("BTN_", "#43a047"),
]


def color(net):
    for prefix, c in NET_COLOR:
        if net == prefix or net.startswith(prefix):
            return c
    return "#777"


# ── the build ────────────────────────────────────────────────────────────────────────────────────
A = Breadboard("Breadboard A", 330, 392, 63, {"to": "+3V3", "ti": "GND", "bi": "GND", "bo": "+3V3"})
Bb = Breadboard("Breadboard B (buttons)", 40, 712, 34, {"to": "unused", "ti": "GND", "bi": "GND", "bo": "unused"})

U1 = devkit("U1", "U1 · CPU / single chip", 92, 330, usb_top=True)
U2 = devkit("U2", "U2 · PPU", 1240, 170, usb_top=False)
TFT = header_module("J1", 'TFT 1.8" ST7735', 470, 60, 300, 190, ["GND", "VCC", "SCL", "SDA", "RES", "DC", "CS", "BLK"], "tft")
TFT.extra.append(f'<rect x="{470 + 30}" y="{60 + 26}" width="240" height="110" rx="3" class="screen"/>')
AMP = header_module("J2", "MAX98357A", 92, 120, 150, 110, ["LRC", "BCLK", "DIN", "GAIN", "SD", "GND", "VIN"], "amp")
AMP.extra.append(f'<circle cx="{92 + 120}" cy="{120 + 40}" r="16" class="spk"/>')
AMP.extra.append(f'<text x="{92 + 120}" y="{120 + 70}" class="part-lbl" text-anchor="middle">8 Ω 1.5 W</text>')
IP = Module("M1", "FM5324 powerbank board", 560, 770, 210, 120, "ip5306", title_dy=48)
for num, (nm, dx) in enumerate([("B+", 40), ("B−", 80), ("5V+", 130), ("5V−", 170)], start=1):
    IP.pin(num, nm, 560 + dx, 770 + 10, "T")
IP.extra.append(f'<rect x="{560 + 80}" y="{770 + 100}" width="50" height="16" rx="3" class="usb"/>')
IP.extra.append(f'<text x="{560 + 105}" y="{770 + 94}" class="part-lbl" text-anchor="middle">USB-C (charging)</text>')
SD = header_module("J6", "microSD module", 270, 130, 160, 96, ["GND", "VCC", "MISO", "MOSI", "SCK", "CS"], "sd")
SD.extra.append(f'<rect x="{270 + 40}" y="{130 + 26}" width="80" height="34" rx="3" class="sdslot"/>')
BAT = Module("BT1", "18650 + holder", 830, 790, 270, 80, "bat", title_dy=28)
BAT.pin(1, "+", 830 + 18, 790 + 10, "T")
BAT.pin(2, "−", 830 + 252, 790 + 10, "T")
BAT.extra.append(f'<rect x="{830 + 30}" y="{790 + 36}" width="210" height="34" rx="18" class="cell"/>')
for m in (U1, U2, TFT, AMP, SD, IP, BAT):
    svg.append(m.draw())
for s in (A.draw(), Bb.draw()):
    svg.insert(0, s)

# Rails of A: top outer = +3V3, top inner = GND, bottom inner = GND, bottom outer = +3V3; tied at the
# right-hand end so both sides carry both.
wire(A.rail("to", 63), A.rail("bo", 63), "+3V3", "jumper", bend=30, label="A top + rail → A bottom + rail")
wire(A.rail("ti", 62), A.rail("bi", 62), "GND", "jumper", bend=22, label="A top − rail → A bottom − rail")
wire(Bb.rail("ti", 34), Bb.rail("bi", 34), "GND", "jumper", bend=22, label="B top − rail → B bottom − rail")
wire(A.rail("bi", 60), Bb.rail("ti", 2), "GND", label="A − rail → B − rail")

# U3: SN74LVC245ADWR on a SOIC-20 to DIP-20 adapter, pin 1 at the top right. A wide-body SOIC needs a
# 0.6 inch adapter, so the legs sit in rows c and g and the board covers d, e and f: only a, b (top) and
# h, i, j (bottom) are free in columns 1-10. Top row: pin 1..10 = cols 10..1; bottom row: 11..20 = 1..10.
dip("U3", "74LVC245 (0.6 inch adapter)", {i: 11 - i for i in range(1, 11)}, {10 + i: i for i in range(1, 11)}, 1, 10, A,
    notch_right=True, rows=("c", "g"))
wire(A.hole("a", 10), A.rail("to", 10), "+3V3", "jumper", label="U3 DIR (1) → +3V3")
for col in (2, 3, 4):
    wire(A.hole("a", col), A.rail("ti", col), "GND", "jumper", label=f"U3 A{9 - col} ({11 - col}) → GND")
wire(A.hole("a", 1), A.rail("ti", 1), "GND", "jumper", label="U3 GND (10) → GND")
wire(A.hole("j", 10), A.rail("bo", 10), "+3V3", "jumper", label="U3 VCC (20) → +3V3")
capacitor("C1", "100n", A.rail("bo", 12), A.rail("bi", 12), "ceramic")
resistor("R11", "10k", A.rail("bo", 9), A.hole("j", 9))      # +3V3 -> GATE_OE: gate off until U1 decides

# R1-R5: U1_IOx (top, cols 12-16) -> WIRE_x (bottom). U3 A0-A4 (top cols 9..5) jumper to the same strips.
LINK = [("12", "SCLK"), ("11", "MOSI"), ("10", "MISO"), ("9", "CS"), ("8", "READY")]
for i, (io, sig) in enumerate(LINK):
    col = 12 + i
    resistor(f"R{1 + i}", "33", A.hole("e", col), A.hole("f", col))
A_SRC = ["b", "a", "b", "a", "b"]      # free holes above the adapter
A_DST = ["d", "c", "d", "c", "d"]
for i in range(5):
    src_col, dst_col = 9 - i, 12 + i
    wire(A.hole(A_SRC[i], src_col), A.hole(A_DST[i], dst_col), f"U1_IO{LINK[i][0]}", "jumper", bend=10 + 6 * i,
         label=f"U3 A{i} → R{1 + i}")

# R6-R10: GATE_x (bottom, cols 18-22) <- U3 B0-B4 (bottom cols 8..4); TFT_x (top).
GATE = ["SCLK", "MOSI", "CS", "DC", "RST"]
for i, sig in enumerate(GATE):
    col = 18 + i
    resistor(f"R{6 + i}", "33", A.hole("f", col), A.hole("e", col))    # pin 1 = GATE (bottom), 2 = TFT
B_SRC = ["h", "i", "j", "h", "i"]      # free holes below the adapter
B_DST = ["g", "h", "i", "j", "g"]
for i, sig in enumerate(GATE):
    wire(A.hole(B_SRC[i], 8 - i), A.hole(B_DST[i], 18 + i), f"GATE_{sig}", "jumper", bend=-(10 + 6 * i),
         label=f"U3 B{i} → R{6 + i}")

# Power section on A, cols 28+
slide_switch("SW9", A, (23, 24, 25))                       # 1 = GND, 2 = PWR_GATE (common), 3 = NC
wire(A.hole("a", 23), A.rail("ti", 23), "GND", "jumper", bend=4, label="SW9 → GND")
sot23("Q1", "SSM3J325F", A, (26, 27, 28))                     # G = PWR_GATE, S = 5V_IN, D = +5V_SYS
wire(A.hole("d", 24), A.hole("d", 26), "PWR_GATE", "jumper", bend=6, label="SW9 middle leg → Q1 G")
resistor("R14", "100k", A.hole("b", 27), A.hole("b", 24))    # 5V_IN -> PWR_GATE
diode("D1", A.hole("c", 28), A.hole("c", 33))               # +5V_SYS -> +5V_U1 (top col 33)
wire(A.hole("d", 28), A.hole("g", 28), "+5V_SYS", "jumper", bend=8, label="+5V_SYS top → bottom (28)")
diode("D2", A.hole("h", 28), A.hole("h", 33))               # +5V_SYS -> +5V_U2 (bottom col 33)
capacitor("C2", "10u", A.hole("a", 33), A.rail("ti", 33), "electrolytic")
regulator("U4", A, (38, 39, 40))
wire(A.hole("d", 33), A.hole("d", 40), "+5V_U1", "jumper", bend=12, label="+5V_U1 → U4 VI")
wire(A.hole("a", 38), A.rail("ti", 37), "GND", "jumper", bend=4, label="U4 GND → GND")
capacitor("C3", "10u", A.hole("a", 39), A.rail("ti", 39), "electrolytic")
wire(A.hole("b", 39), A.hole("b", 44), "+3V3_AUD", "jumper", bend=10, label="U4 VO → C4 column")
capacitor("C4", "470u", A.hole("a", 44), A.rail("ti", 44), "electrolytic")
wire(A.hole("c", 44), A.hole("c", 49), "+3V3_AUD", "jumper", bend=10, label="C4 column → C5 column")
capacitor("C5", "100n", A.hole("a", 49), A.rail("ti", 49), "ceramic")
resistor("R12", "100k", A.hole("e", 54), A.hole("f", 54))    # BAT+ (top) -> BAT_SENSE (bottom)
resistor("R13", "100k", A.hole("j", 54), A.rail("bi", 54))
wire(A.hole("h", 54), A.hole("h", 57), "BAT_SENSE", "jumper", bend=8, label="BAT_SENSE → C6 column")
capacitor("C6", "100n", A.hole("j", 57), A.rail("bi", 57), "ceramic")

# Mode: PPU_EN = U2's EN line. SW11 pulls it to GND (U2 held in reset = single chip); R15 holds it
# low when U2 is absent. U1 reads it on IO2.
slide_switch("SW11", A, (58, 59, 60))                      # 1 = GND, 2 = PPU_EN (common), 3 = NC
wire(A.hole("a", 58), A.rail("ti", 58), "GND", "jumper", bend=4, label="SW11 → GND")
resistor("R15", "470k", A.hole("b", 59), A.rail("ti", 59))
resistor("R17", "470k", A.hole("d", 59), A.hole("f", 59))   # PPU_EN (top) -> PPU_DET (bottom) -> U1 IO2
resistor("R16", "1k", A.hole("b", 61), A.rail("ti", 61))    # U2 IO41 role strap

# F1: polyfuse between the cell's + (BAT_RAW, col 52) and BAT+ (col 54)
ptc("F1", A.hole("c", 52), A.hole("c", 54))
# JP1 (optional): a removable wire joining +5V_U1 (U4's VI column) and +5V_U2 (D2's cathode column)
link_jumper("JP1", A.hole("c", 40), A.hole("g", 33))

# Buttons on B: pin 1 (GPIO) on the right leg, pin 2 (GND) on the left leg, jumper from the left strip to GND.
BTNS = [("SW1", "LEFT", 4), ("SW2", "UP", 5), ("SW3", "RIGHT", 6), ("SW4", "DOWN", 7),
        ("SW5", "A", 15), ("SW6", "B", 16), ("SW7", "X", 17), ("SW8", "Y", 18), ("SW10", "DEBUG", 21)]
btn_cols = {}
for i, (ref, label, gpio) in enumerate(BTNS):
    k = 3 + 7 * (i % 4) if ref != "SW10" else 31
    top = i < 4 or ref == "SW10"
    r_leg = "c" if top else "h"
    button(ref, label, Bb.hole(r_leg, k + 3), Bb.hole(r_leg, k))
    if top:
        wire(Bb.hole("a", k), Bb.rail("ti", k), "GND", "jumper", bend=4, label=f"{ref} → GND")
        btn_cols[ref] = Bb.hole("a", k + 3)
    else:
        wire(Bb.hole("j", k), Bb.rail("bi", k), "GND", "jumper", bend=4, label=f"{ref} → GND")
        btn_cols[ref] = Bb.hole("j", k + 3)

# Off-board wires: U1
wire(U1.pt(1), A.rail("to", 3), "+3V3", label="U1 3V3 → + rail")
wire(U1.pt(22), A.rail("ti", 6), "GND", label="U1 GND → − rail")
wire(U1.pt(21), A.hole("b", 33), "+5V_U1", label="U1 5V ← D1")
for i, (io, sig) in enumerate(LINK):
    wire(U1.pt({"12": 18, "11": 17, "10": 16, "9": 15, "8": 12}[io]), A.hole("a", 12 + i) if i != 3 else A.hole("b", 15),
         f"U1_IO{io}", label=f"U1 IO{io} → R{1 + i}")
wire(U1.pt(19), AMP.pt(2), "I2S_BCLK", label="U1 IO13 → amp BCLK")
wire(U1.pt(20), AMP.pt(1), "I2S_LRC", label="U1 IO14 → amp LRC")
wire(U1.pt(13), AMP.pt(3), "I2S_DIN", label="U1 IO3 → amp DIN")
wire(U1.pt(26), A.hole("g", 54), "BAT_SENSE", label="U1 IO1 ← BAT_SENSE")
for ref, label, gpio in BTNS:
    name = f"IO{gpio}"
    pin = J1_ORDER.index(name) + 1 if name in J1_ORDER else 23 + J3_ORDER.index(name)
    wire(U1.pt(pin), btn_cols[ref], f"BTN_{label}", label=f"U1 IO{gpio} → {ref} ({label})")

# U2
wire(U2.pt(3), A.hole("c", 59), "PPU_EN", label="U2 EN → PPU_EN (SW11)")
wire(U2.pt(29), A.hole("a", 61), "U2_ID", label="U2 IO41 → R16 (role strap)")
wire(U1.pt(28), A.hole("i", 9), "GATE_OE", label="U1 IO42 → U3 /OE (19)")
wire(U1.pt(27), A.hole("g", 59), "PPU_DET", label="U1 IO2 ← R17 (PPU_DET)")
wire(U2.pt(22), A.rail("bi", 25), "GND", label="U2 GND → − rail")
wire(U2.pt(23), A.rail("bi", 27), "GND", label="U2 GND (J3 pin 1) → − rail, run beside the SPI wires")
wire(U2.pt(21), A.hole("j", 33), "+5V_U2", label="U2 5V ← D2")
for i, (io, sig) in enumerate(LINK):
    wire(U2.pt({"SCLK": 4, "MOSI": 5, "MISO": 6, "CS": 7, "READY": 8}[sig]), A.hole("j", 12 + i), f"WIRE_{sig}",
         label=f"U2 {J1_ORDER[{'SCLK': 4, 'MOSI': 5, 'MISO': 6, 'CS': 7, 'READY': 8}[sig] - 1]} ← R{1 + i} (WIRE_{sig})")
U2_TFT = {"SCLK": 18, "MOSI": 17, "CS": 16, "DC": 15, "RST": 12}
for i, sig in enumerate(GATE):
    wire(U2.pt(U2_TFT[sig]), A.hole("b", 18 + i), f"TFT_{sig}", label=f"U2 {J1_ORDER[U2_TFT[sig] - 1]} → TFT_{sig}")

# TFT
TFT_PIN = {"SCLK": 3, "MOSI": 4, "RST": 5, "DC": 6, "CS": 7}
for i, sig in enumerate(GATE):
    wire(TFT.pt(TFT_PIN[sig]), A.hole("a", 18 + i), f"TFT_{sig}", label=f"TFT {['SCL', 'SDA', 'CS', 'DC', 'RES'][i]} ← R{6 + i}")
wire(TFT.pt(1), A.rail("ti", 24), "GND", label="TFT GND → − rail")
wire(TFT.pt(2), A.rail("to", 25), "+3V3", label="TFT VCC → + rail")
wire(TFT.pt(8), A.rail("to", 26), "+3V3", label="TFT BLK → + rail")

# Amp
wire(AMP.pt(6), A.rail("ti", 47), "GND", label="amp GND → − rail")
wire(AMP.pt(7), A.hole("b", 49), "+3V3_AUD", label="amp VIN ← +3V3_AUD")

# powerbank board and battery
wire(U1.pt(31), SD.pt(5), "SD_SCK", label="U1 IO39 → SD SCK")
wire(U1.pt(30), SD.pt(3), "SD_MISO", label="U1 IO40 ← SD MISO")
wire(U1.pt(39), SD.pt(4), "SD_MOSI", label="U1 IO47 → SD MOSI")
wire(U1.pt(32), SD.pt(6), "SD_CS", label="U1 IO38 → SD CS")
wire(SD.pt(1), A.rail("ti", 31), "GND", label="SD GND → − rail")
wire(SD.pt(2), A.hole("e", 33), "+5V_U1", label="SD VCC ← +5V_U1")
wire(IP.pt(3), A.hole("a", 27), "5V_IN", label="Powerbank 5V+ → Q1 S")
wire(IP.pt(4), A.rail("bi", 40), "GND", label="Powerbank 5V− → − rail")
wire(IP.pt(1), A.hole("a", 54), "BAT+", label="Powerbank B+ ← cell +")
wire(IP.pt(2), A.rail("bi", 44), "GND", label="Powerbank B− → − rail")
wire(BAT.pt(1), A.hole("b", 52), "BAT_RAW", label="cell + → F1")
wire(BAT.pt(2), A.rail("bi", 50), "GND", label="cell − → − rail")


# ── verification against the schematic netlist ──────────────────────────────────────────────────
def verify():
    root = parse(open(NETLIST, encoding="utf-8").read())[0]
    want = {}
    for n in find_all(find(root, "nets"), "net"):
        name = str(find(n, "name")[1]).lstrip("/")
        pins = {(str(find(x, "ref")[1]), str(find(x, "pin")[1])) for x in find_all(n, "node")}
        pins = {p for p in pins if p[0] not in NOT_ON_BREADBOARD}
        if pins:
            want[name] = pins
    groups = defaultdict(set)
    for key in list(dsu.p):
        if key[0] == "PIN" and key[1] not in ("M1",):
            groups[dsu.find(key)].add((key[1], key[2]))
    got_by_pin = {}
    for g, pins in groups.items():
        for p in pins:
            got_by_pin[p] = pins
    errors = []
    for name, pins in want.items():
        first = next(iter(pins))
        group = got_by_pin.get(first, {first})
        if name.startswith("unconnected-"):
            if len(group) > 1:
                errors.append(f"{name}: should be open but joins {sorted(group)}")
            continue
        if group != pins:
            errors.append(f"{name}: missing {sorted(pins - group)} extra {sorted(group - pins)}")
    # every wire's declared net must be the net its endpoints carry
    pin_net = {p: n for n, ps in want.items() for p in ps}
    for a, b, net, kind, label in wires:
        g = groups.get(dsu.find(a.node), set())
        nets = {pin_net[p] for p in g if p in pin_net}
        if nets and nets != {net}:
            errors.append(f"wire '{label}' declared {net} but carries {sorted(nets)}")
    return errors, len([n for n in want if not n.startswith("unconnected-")])


# ── part info for the interactive panel ─────────────────────────────────────────────────────────────
ROLE = {
    "U1": "ESP32-S3 DevKit. Runs everything in single-chip mode; in two-chip mode it keeps the emulator (CPU), audio, buttons, SD and battery sense, and sends the drawing commands to U2 over SPI.",
    "U2": "ESP32-S3 DevKit, used only in two-chip mode (PPU). Builds the picture from U1's drawing commands and drives the display directly. Held in reset while SW11 is on SINGLE.",
    "U3": "Display gate (SN74LVC245 on a SOIC-20 adapter). Passes U1's GPIO 8-12 signals to the display, or blocks them. DIR is fixed at 1, /OE = GATE_OE (U1 IO42); while it is off its outputs are high-impedance.",
    "U4": "LD1117V33 regulator. Makes a separate 3.3 V (+3V3_AUD) for the amplifier from U1's 5 V line, so audio current peaks do not pull the ESP32's supply down.",
    "Q1": "P-channel MOSFET (SSM3J325F), the power side of the on/off switch. Passes the 5 V from the powerbank board (5V_IN) to +5V_SYS; SW9 drives its gate.",
    "D1": "1N5819 Schottky, from +5V_SYS to U1's 5V pin. Keeps the 5 V of a USB cable plugged into U1 from flowing back into the battery side.",
    "D2": "1N5819 Schottky, from +5V_SYS to U2's 5V pin. Keeps the 5 V of a USB cable plugged into U2 from flowing back into the battery side.",
    "F1": "Polyfuse (3 A) between the cell and the circuit. A short heats it up and it cuts the current; it recovers by itself once it cools.",
    "JP1": "Optional link. Fitted, it joins the two boards' 5 V lines, so one USB cable powers both.",
    "R11": "10 kΩ pull-up that holds GATE_OE at 1: the display gate stays off until U1 decides.",
    "R12": "100 kΩ, upper resistor of the battery divider (BAT+ → BAT_SENSE).",
    "R13": "100 kΩ, lower resistor of the battery divider (BAT_SENSE → GND). A full cell at 4.2 V reads 2.1 V.",
    "R14": "100 kΩ, pulls Q1's gate to its source: with SW9 off the MOSFET stays off.",
    "R15": "470 kΩ pull-down. Holds PPU_EN at 0 when U2 is not plugged in, so U1 picks single-chip mode.",
    "R16": "1 kΩ role strap. Pulls IO41 to GND in U2's socket; the firmware reads this pin to learn which socket it is in.",
    "R17": "470 kΩ. U1 reads PPU_EN through it (PPU_DET); it keeps an unpowered U1 from pulling U2's EN line down.",
    "C1": "100 nF, supply decoupling for U3.",
    "C2": "10 µF, input capacitor of the LD1117.",
    "C3": "10 µF, output capacitor of the LD1117; the regulator needs it to be stable.",
    "C4": "470 µF, the main reservoir on the amplifier supply; covers the current peaks of loud audio.",
    "C5": "100 nF, filters high-frequency noise on the amplifier supply.",
    "C6": "100 nF, steadies the battery sense line (BAT_SENSE) so the ADC reading is stable.",
    "SW9": "Power switch. Its middle leg goes to Q1's gate; on the GND side the MOSFET turns on and the boards get power.",
    "SW10": "DEBUG button (U1 IO21). The firmware does not read it yet.",
    "SW11": "Mode switch. SINGLE: pulls U2's EN line to GND (U2 in reset, U1 runs single-chip). DUAL: U2 runs and U1 is the CPU.",
    "J1": "1.8 inch ST7735 TFT display (128×160, SPI). Its signals go to U2 directly and to U1 through the display gate (U3).",
    "J2": "MAX98357A I2S audio amplifier. Takes digital audio from U1 and drives the 8 Ω speaker; at most about 0.7 W at 3.3 V.",
    "J6": "microSD module (SPI) on U1. Supplied from 5 V, with its own regulator down to 3.3 V.",
    "M1": "FM5324 powerbank board. Charges the 18650 from USB-C and boosts it to 5 V (5V_IN).",
    "BT1": "18650 Li-ion cell (3.0-4.2 V). Goes through F1 to the BAT+ line and from there to the powerbank board.",
}
for _i, _sig in enumerate(["SCLK", "MOSI", "MISO", "CS", "READY"]):
    ROLE[f"R{1 + _i}"] = f"33 Ω series resistor on the U1-U2 SPI link ({_sig}). Damps the reflections of the 40 MHz edges."
for _i, _sig in enumerate(["SCLK", "MOSI", "CS", "DC", "RST"]):
    ROLE[f"R{6 + _i}"] = f"33 Ω series resistor on the line from the display gate to the display ({_sig})."
for _ref, _lbl, _gpio in [("SW1", "LEFT", 4), ("SW2", "UP", 5), ("SW3", "RIGHT", 6), ("SW4", "DOWN", 7),
                          ("SW5", "A", 15), ("SW6", "B", 16), ("SW7", "X", 17), ("SW8", "Y", 18)]:
    ROLE[_ref] = f"Game button {_lbl} (U1 IO{_gpio}). Pressing it pulls the pin to GND; the pull-up is inside the ESP32."


def _pin_key(p):
    return (0, int(p)) if p.isdigit() else (1, p)


def part_data():
    """{ref: {t, d, p: [[pin, name, net, [other refs]]], n: [nets]}}, {net: [refs]}, {net: colour} from the
    breadboard model itself (strips, rails, wires), named with the schematic's nets and pin names."""
    root = parse(open(NETLIST, encoding="utf-8").read())[0]
    values = {str(find(c, "ref")[1]): str(find(c, "value")[1]) for c in find_all(find(root, "components"), "comp")}
    pin_net, pin_name = {}, {}
    for n in find_all(find(root, "nets"), "net"):
        name = str(find(n, "name")[1]).lstrip("/")
        for node in find_all(n, "node"):
            key = (str(find(node, "ref")[1]), str(find(node, "pin")[1]))
            pin_net[key] = name
            pf = find(node, "pinfunction")
            if pf:
                fn = str(pf[1])
                suffix = "_" + key[1]
                pin_name[key] = fn[: -len(suffix)] if fn.endswith(suffix) else fn
    for m in (IP, BAT):
        for num, (_x, _y, nm, _side) in m.pins.items():
            pin_name.setdefault((m.ref, num), nm)
    values.setdefault("M1", "FM5324")
    groups = defaultdict(set)
    for key in list(dsu.p):
        if key[0] == "PIN":
            groups[dsu.find(key)].add((key[1], key[2]))
    gnet = {}
    for g, ps in groups.items():
        names = sorted({pin_net[p] for p in ps if p in pin_net and not pin_net[p].startswith("unconnected-")})
        gnet[g] = names[0] if names else None
    parts, netparts = {}, defaultdict(set)
    for g, ps in groups.items():
        if gnet[g]:
            netparts[gnet[g]] |= {r for r, _ in ps if r not in NOT_ON_BREADBOARD}
    for ref in sorted({r for ps in groups.values() for r, _ in ps}):
        if ref in NOT_ON_BREADBOARD:
            continue
        rows, nets = [], set()
        for g, ps in groups.items():
            for r, pin in ps:
                if r != ref or not gnet[g]:
                    continue
                others = sorted({o for o, _ in ps if o != ref and o not in NOT_ON_BREADBOARD})
                rows.append([pin, pin_name.get((ref, pin), pin), gnet[g], others])
                nets.add(gnet[g])
        rows.sort(key=lambda row: _pin_key(row[0]))
        parts[ref] = {"t": f"{ref} · {values.get(ref, '')}".rstrip(" ·"), "d": ROLE.get(ref, ""), "p": rows, "n": sorted(nets)}
    netparts = {n: sorted(r) for n, r in netparts.items()}
    return parts, netparts, {n: color(n) for n in netparts}


INTERACT_JS = open(os.path.join(HERE, "breadboard_interact.js"), encoding="utf-8").read()


# ── page ─────────────────────────────────────────────────────────────────────────────────────────
def wires_svg():
    out = []
    for a, b, net, kind, label in wires:
        d = wire_path(a, b, kind, None)
        cls = "jumper" if kind == "jumper" else "wire"
        out.append(f'<g class="w {cls}" data-net="{html.escape(net)}"><title>{html.escape(net)}: {html.escape(label or "")}</title>'
                   f'<path d="{d}" class="w-under"/><path d="{d}" class="w-line" stroke="{color(net)}"/>'
                   f'<circle cx="{a.x:.1f}" cy="{a.y:.1f}" r="2.3" fill="{color(net)}" class="w-end"/>'
                   f'<circle cx="{b.x:.1f}" cy="{b.y:.1f}" r="2.3" fill="{color(net)}" class="w-end"/></g>')
    return "".join(out)


STEPS = [
    ("Rails and links between the breadboards", lambda l: l.startswith(("A top", "A −", "B top")),
     "With the multimeter on continuity: each rail end to end, and each link between the two breadboards."),
    ("U3 (SN74LVC245ADWR on its adapter) and its short jumpers", lambda l: l.startswith("U3"), None),
    ("Power and audio section (SW9, Q1, D1, D2, U4)", lambda l: l.startswith(("+5V", "U4", "C4", "BAT_SENSE", "SW9")), None),
    ("Buttons", lambda l: l.startswith("SW"), None),
    ("U1 wires", lambda l: l.startswith("U1"),
     "Plug in U1 alone on USB and flash board_test. U4's output (column 39) reads 3.3 V. "
     "<code>m</code>: IO2 = 0, IO41 = 1. <code>b</code>: every button prints pressed, then released."),
    ("U2 wires (two-chip mode only)", lambda l: l.startswith("U2"),
     "Plug in U2 and power both boards. <code>m</code> on U1: IO2 = 1 with SW11 on DUAL, 0 on SINGLE."),
    ("TFT and amplifier", lambda l: l.startswith(("TFT", "amp")),
     "SW11 on SINGLE. <code>d</code>: the screen shows red, green, blue, white, then EMU16. "
     "<code>t</code>: two notes, the second one higher. Then flash <code>auto</code> on both boards (U2 with SW11 on DUAL): "
     "the menu comes up in both SW11 positions, and moving SW11 restarts U1."),
    ("SD module", lambda l: l.startswith("SD") or "→ SD" in l or "← SD" in l,
     "With board_test on U1 and a card in: <code>s</code> prints the card type, its size and its files."),
    ("Powerbank board and cell (last)", lambda l: l.startswith(("Powerbank", "cell")),
     "USB cables out. SW9 on: the board starts from the cell without pressing the module's button, in both SW11 positions. "
     "With board_test on U1, <code>v</code> reads the cell voltage. SW9 off: everything goes dark."),
]


def wire_table():
    rows = []
    seen = set()
    for title, pred, check in STEPS:
        items = [(i, w) for i, w in enumerate(wires) if i not in seen and pred(w[4] or "")]
        if not items:
            continue
        rows.append(f'<tr class="grp"><th colspan="4">{html.escape(title)}</th></tr>')
        for i, (a, b, net, kind, label) in items:
            seen.add(i)
            rows.append(f'<tr data-net="{html.escape(net)}"><td><input type="checkbox" id="w{i}" aria-label="fitted"></td>'
                        f'<td><span class="sw" style="background:{color(net)}"></span>{html.escape(label or "")}</td>'
                        f'<td class="m">{html.escape(a.label)} → {html.escape(b.label)}</td><td class="m">{html.escape(net)}</td></tr>')
        if check:
            rows.append(f'<tr class="chk"><td></td><td colspan="3"><b>Check:</b> {check}</td></tr>')
    assert len(seen) == len(wires), [w[4] for i, w in enumerate(wires) if i not in seen]
    return "\n".join(rows)


def parts_list():
    return [
        ("U3", "SN74LVC245ADWR soldered on a SOIC-20 → DIP-20 adapter (0.6 inch wide)",
         "A, columns 1–10, over the channel; legs in rows c and g; pin 1 at the top right"),
        ("R1–R5", "33 Ω", "A, columns 12–16, across the channel"),
        ("R6–R10", "33 Ω", "A, columns 18–22, across the channel"),
        ("R11", "10 kΩ", "A, bottom + rail → j9"),
        ("SW11", "slide switch (mode); bend its two metal frame tabs up, out of the board", "A, e58–e60"),
        ("R15", "470 kΩ (yellow-violet-yellow)", "A, b59 → top − rail"),
        ("R17", "470 kΩ (yellow-violet-yellow)", "A, d59 → f59 (across the channel)"),
        ("R16", "1 kΩ", "A, b61 → top − rail"),
        ("C1", "100 nF", "A, between the bottom rails, column 12"),
        ("SW9", "slide switch; bend its two metal frame tabs up, out of the board", "A, e23–e25"),
        ("Q1", "SSM3J325F soldered on a SOT23-3 → DIP adapter", "A, e26 (G), e27 (S), e28 (D); follow the adapter's pin labels"),
        ("R14", "100 kΩ", "A, b27 → b24"),
        ("D1, D2", "1N5819", "A, c28→c33 and h28→h33; banded end in column 33"),
        ("U4", "LD1117V33", "A, e38 (GND), e39 (VO), e40 (VI)"),
        ("C2, C3", "10 µF", "A, a33 and a39 → top − rail; long leg (+) in the hole"),
        ("C4", "470 µF", "A, a44 → top − rail"),
        ("C5", "100 nF", "A, a49 → top − rail"),
        ("JP1", "short wire (optional): joins the two boards' 5 V", "A, c40 → g33; read \"Rules for powering the boards\" above first"),
        ("F1", "polyfuse, 3 A (Fuzetec FRX300-60F)", "A, c52 → c54 (bend the 10.2 mm-apart legs in to two columns)"),
        ("R12, R13", "100 kΩ", "A, e54→f54 and j54 → bottom − rail"),
        ("C6", "100 nF", "A, j57 → bottom − rail"),
        ("SW1–SW8", "6×6 mm push button", "B, legs three columns apart"),
        ("SW10", "6×6 mm push button (DEBUG)", "B, c31–c34; U1 IO21"),
    ]


CSS = """
<title>EMU16 Breadboard</title>
<meta name="claude:viewport-fit-sides" content="cover">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Barlow+Condensed:wght@600;700&family=IBM+Plex+Sans:wght@400;600&family=IBM+Plex+Mono:wght@400;600&display=swap">
<style>
/* Layout: one reading column; the breadboard sheet runs wider and scrolls on its own. The sheet is a
   physical object, so it keeps its light colours in both themes. */
:root{--bg:#f3f6f1;--sheet:#e9ede6;--fg:#17241d;--mute:#56665c;--line:#c9d4cb;--accent:#0b6b4a;--box:#ffffff;--ok-bg:#e3f2e6;--ok-fg:#1d5b2b;
--disp:"Barlow Condensed","Arial Narrow",sans-serif;--body:"IBM Plex Sans",system-ui,sans-serif;--mono:"IBM Plex Mono",Consolas,monospace}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){--bg:#0e1612;--sheet:#1b2620;--fg:#e4ece6;--mute:#9aaaa0;--line:#2c3a32;--accent:#55c79c;--box:#1a2620;--ok-bg:#183524;--ok-fg:#9fe0b3;color-scheme:dark}}
:root[data-theme="dark"]{--bg:#0e1612;--sheet:#1b2620;--fg:#e4ece6;--mute:#9aaaa0;--line:#2c3a32;--accent:#55c79c;--box:#1a2620;--ok-bg:#183524;--ok-fg:#9fe0b3;color-scheme:dark}
body{background:var(--bg);color:var(--fg);font:16px/1.6 var(--body)}
.wrap{max-width:1180px;margin:0 auto;padding-block:36px 72px;padding-left:max(16px,env(safe-area-inset-left,0px));padding-right:max(16px,env(safe-area-inset-right,0px));display:grid;gap:36px}
.wrap>*{min-width:0}section{display:grid;gap:12px}section>*{min-width:0}
.eyebrow{font:600 12px var(--mono);letter-spacing:.08em;color:var(--accent);text-transform:uppercase}
h1{font:700 clamp(38px,6vw,56px)/1 var(--disp);margin:6px 0 12px;text-wrap:balance}
h2{font:700 28px/1.1 var(--disp);margin:0;text-wrap:balance}
.how h3{font:700 21px/1.2 var(--disp);margin:14px 0 0;text-wrap:balance}
.flow{font:13px/1.6 var(--mono);background:var(--box);border:1px solid var(--line);padding:10px 12px;overflow-x:auto}
table.mini{max-width:100%;display:block;overflow-x:auto}
p{margin:0;max-width:72ch}ul{margin:0;padding-left:22px;display:grid;gap:6px;max-width:76ch}
code,.m{font-family:var(--mono);font-size:13px}
.ok{background:var(--ok-bg);color:var(--ok-fg);padding:10px 14px;font-size:15px}
.board{overflow-x:auto;background:var(--sheet);border:1px solid var(--line);padding:10px}
.board svg{display:block;width:100%;min-width:1100px;height:auto}
.hint{font-size:14px;color:var(--mute)}
.legend{display:flex;flex-wrap:wrap;gap:6px 14px;font:12px var(--mono)}
.legend button{font:inherit;color:var(--fg);background:var(--box);border:1px solid var(--line);border-radius:3px;padding:2px 8px;cursor:pointer;display:flex;align-items:center;gap:6px}
.legend button:focus-visible{outline:2px solid var(--accent);outline-offset:1px}
.sw{display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:6px;vertical-align:middle}
.tbl{overflow-x:auto}
table{border-collapse:collapse;width:100%;font-size:14px}
th{font:600 12px var(--mono);text-align:left;color:var(--mute)}
th,td{padding:6px 10px;border-bottom:1px solid var(--line);vertical-align:top}
tr.chk td{background:var(--ok-bg);border-left:3px solid var(--accent);padding:8px 10px}
tr.grp th{font:700 18px var(--disp);color:var(--fg);padding-top:18px;text-transform:none}
tr.done td{opacity:.45;text-decoration:line-through}
tr[data-net]{cursor:default}
/* sheet (fixed light palette: a picture of real parts) */
svg text{font-family:"IBM Plex Mono",Consolas,monospace}
.bb-body{fill:#f7f5ef;stroke:#cfcac0}.bb-gap{fill:#e6e1d6}.hole{fill:#4a4a4a}
.bb-name{font:700 14px "Barlow Condensed",sans-serif;fill:#4b5a50}
.row-lbl,.col-lbl{font-size:7px;fill:#8a877f;text-anchor:middle}
.rail-plus{stroke:#d93025;stroke-width:1.2}.rail-minus{stroke:#1e5bb8;stroke-width:1.2}.rail-lbl{font-size:9px;fill:#6b6b6b}
.mod-body{stroke:#123;stroke-width:1}.devkit .mod-body{fill:#2d3135}.tft .mod-body{fill:#1f5fa8}.amp .mod-body{fill:#1d4fa0}
.ip5306 .mod-body{fill:#1d6b3a}.sd .mod-body{fill:#1b4f9c}.sdslot{fill:#c0c4c8;stroke:#6b7075}.bat .mod-body{fill:#3a3a3a}
.mod-title{font:700 13px "Barlow Condensed",sans-serif;fill:#fff;text-anchor:middle}
.pin{fill:#d4b04c;stroke:#6a5512;stroke-width:.6}.pin-lbl{font-size:7px;fill:#e8ecf0}
.usb{fill:#bfc5ca;stroke:#7a8086}.ant{fill:#c8a85a;opacity:.8}.can{fill:#b9bec3;stroke:#7d8287}.can-lbl{font-size:7px;fill:#333;text-anchor:middle}
.screen{fill:#0d1b2a;stroke:#000}.spk{fill:#222;stroke:#888;stroke-width:2}.cell{fill:#2f7d4f;stroke:#173}
.lead{stroke:#9a9a9a;stroke-width:1.3}.res-body{fill:#e7c89a;stroke:#9c7f55;stroke-width:.6}
.cap-cer{fill:#d9822b;stroke:#8a4c12;stroke-width:.6}.cap-el{fill:#2c5fa8;stroke:#14325d}.cap-stripe{fill:none;stroke:#cfd8e3;stroke-width:2}
.diode{fill:#1d1d1d}.diode-band{fill:#d0d0d0}.ptc{fill:#e3b23c;stroke:#8a6a10;stroke-width:.6}
.opt-wire{fill:none;stroke:#f08c00;stroke-width:2;stroke-dasharray:5 3;stroke-linecap:round}.opt-end{fill:#f08c00}
.btn-body{fill:#2b2b2b;stroke:#111}.btn-cap{fill:#6b4f3a;stroke:#3a2a1f}.leg-dot{fill:#b0b0b0}
.dip{fill:#202124}.dip-notch{fill:#f7f5ef}.dip-dot{fill:#9aa0a6}.dip-lbl{font-size:8px;fill:#e8eaed;text-anchor:middle}
.adapter{fill:#2f6b3f;stroke:#1d4a2a}.sot{fill:#1d1d1d}.tab{fill:#b8bcc0;stroke:#7d8287}.to220{fill:#1d1d1d}.sw-body{fill:#2b2b2b}.sw-knob{fill:#9aa0a6}
.part-lbl{font-size:7.5px;fill:#333}
.w-under{fill:none;stroke:#fff;stroke-width:3.6;opacity:.85}.w-line{fill:none;stroke-width:2;stroke-linecap:round}
.jumper .w-line{stroke-width:1.8}
svg [data-ref]{cursor:pointer}
svg.focus .w{opacity:.1}svg.focus .part,svg.focus .mod{opacity:.22}
svg.focus .w.hl,svg.focus .hl2,svg.focus .sel{opacity:1}svg.focus .w.hl .w-line{stroke-width:3}svg.focus .w.hlbig{opacity:.55}
svg.focus .hl2{filter:drop-shadow(0 0 2px #2e7dff)}
svg.focus .sel{filter:drop-shadow(0 0 3px #ffb300) drop-shadow(0 0 7px #ffb300)}
.board-wrap{position:relative}
.info{background:var(--box);border:1px solid var(--line);padding:12px 14px;font-size:14px;margin-top:10px;max-height:340px;overflow:auto}
@media (min-width:1000px){.info{position:absolute;right:14px;bottom:14px;width:330px;max-height:46%;margin:0;box-shadow:0 2px 10px rgba(0,0,0,.12)}}
/* Phones and tablets: the sheet scrolls sideways inside its frame, and the part/net panel sticks to the
   bottom of the screen while the sheet is in view, so a tapped part's pins are visible without scrolling. */
@media (max-width:999px){.board{max-height:72vh;overflow:auto;-webkit-overflow-scrolling:touch}
.board svg{min-width:960px}
.info{position:sticky;bottom:env(safe-area-inset-bottom,0px);max-height:42vh;box-shadow:0 -2px 12px rgba(0,0,0,.18);z-index:2}
.legend{max-height:160px;overflow-y:auto}
.legend button{padding:6px 10px}
td input[type=checkbox]{width:22px;height:22px}}
.info-k{font:600 11px var(--mono);letter-spacing:.08em;text-transform:uppercase;color:var(--accent)}
.info-t{font:700 20px/1.2 var(--disp);margin:2px 0 4px}
.info-d{margin:0 0 8px;color:var(--fg)}
.info-tbl{font-size:12.5px}.info-tbl th,.info-tbl td{padding:3px 6px}
.info .ref{font:12px var(--mono);color:var(--accent);background:none;border:1px solid var(--line);border-radius:3px;padding:0 5px;margin:1px;cursor:pointer}
.info .dim{color:var(--mute)}
@media (prefers-reduced-motion:no-preference){.part,.mod{transition:opacity .12s}}
@media (prefers-reduced-motion:no-preference){.w{transition:opacity .12s}}
</style>
"""


HOW_HTML = open(os.path.join(HERE, "breadboard_howto.html"), encoding="utf-8").read()


def page(errors, nnets):
    nets = sorted({w[2] for w in wires})
    legend = "".join(f'<button type="button" data-net="{html.escape(n)}" id="n-{i}"><span class="sw" style="background:{color(n)}"></span>{html.escape(n)}</button>'
                     for i, n in enumerate(nets))
    pinfo, netparts, netcolor = part_data()
    data_js = ('var PARTS=' + json.dumps(pinfo, ensure_ascii=False) + ';var NETPARTS=' + json.dumps(netparts, ensure_ascii=False)
               + ';var NETCOLOR=' + json.dumps(netcolor) + ';').replace('</', '<\\/')
    parts = "".join(f"<tr><td class='m'>{r}</td><td>{html.escape(v)}</td><td>{html.escape(w)}</td></tr>" for r, v, w in parts_list())
    body = f"""
<div class="wrap">
<header>
<div class="eyebrow">EMU16 · same connections as schematic rev 0.2</div>
<h1>EMU16 Breadboard</h1>
<p class="lead">The whole circuit of the carrier board, built on two breadboards. The ESP32 boards, the TFT, the amplifier, the SD module, the powerbank board (FM5324) and the cell holder sit off the breadboards and are wired to them.</p>
</header>
<div class="ok">Every strip, rail, leg and wire in this drawing was compared automatically with the schematic's netlist: {nnets} nets are identical, and the pins that must stay open are open.</div>
<section>
<div class="legend" role="group" aria-label="Nets">{legend}</div>
<p class="hint">Hover over a part (resistor, diode, IC, module, button): the part, every wire on it and the parts it connects to are highlighted, and its pins are listed at the bottom right. Hover over a wire, or over a net above, to highlight that net. Click to keep the selection; Esc or a click on empty space clears it. On a phone, swipe the drawing to move around it and tap a part or a wire: its details appear at the bottom of the screen.</p>
<div class="board-wrap"><div class="board"><svg id="sheet" viewBox="0 0 {W} {H}" role="img" aria-label="EMU16 breadboard layout">{''.join(svg)}{wires_svg()}</svg></div>
<aside id="info" class="info" aria-live="polite"><div class="info-k">Info</div><p class="info-d">Hover over or tap a part or a wire.</p></aside></div>
</section>
{HOW_HTML}
<section>
<h2>Before you build</h2>
<ul>
<li><b>Testing as you build:</b> <code>hardware/bringup/board_test</code> is a test program for U1. Flash it with <code>pio run -t upload -t monitor</code> from that folder and type one letter in the serial monitor: <code>t</code> tone, <code>s</code> SD card, <code>b</code> buttons, <code>d</code> display, <code>m</code> mode and role lines, <code>v</code> battery voltage. The wire list below says after which step to check what.</li>
<li><b>Powering the boards:</b> with both boards plugged in, power both: two USB cables, or the powerbank board, or one USB cable with JP1 fitted. If only one is powered, the other is half-fed through the signal wires. Details in "How it works".</li>
<li><b>Mode:</b> at boot U1 reads U2's EN line (PPU_EN) on IO2 through R17. With SW11 on SINGLE, U2 is held in reset and U1 starts in single-chip mode; on DUAL, U2 runs and U1 is the CPU. Unplugging U2 also means single chip. U1 opens the display gate itself through IO42; the 10 kΩ keeps it off until then.</li>
<li><b>Firmware:</b> flash the <code>auto</code> build on both boards. It reads the role strap and PPU_EN at boot and opens the display gate only in single-chip mode. Flash U2 with SW11 on DUAL: on SINGLE it is held in reset and the upload does not start.</li>
<li><b>Fixed builds:</b> <code>cpu</code> on U1 with <code>ppu</code> on U2 also runs two chips. A fixed <code>single</code> build never opens the display gate, so the screen stays dark with it. To try one anyway, tie the free hole h9 (the column of U3 pin 19) to GND with a wire and keep SW11 on SINGLE. <b>Remove that wire before going back to two chips:</b> left in, U1 and U2 both drive the five display lines.</li>
<li><b>U3 adapter:</b> the adapter for a wide-body SOIC-20 is 0.6 inch (15.24 mm) wide; its legs sit in rows c and g and cover the holes of d, e and f. The drawing assumes this. If your adapter is 0.3 inch wide, the legs land in e and f; the columns stay the same, so the connections do not change.</li>
<li><b>Not on the breadboard:</b> D3 (1N5822, reverse-battery protection; its leads do not fit a breadboard hole) and JP2–JP6 (solder jumpers on the PCB). So on the breadboard, check the cell's polarity twice before you insert it.</li>
<li><b>C7 (470 µF) goes on the powerbank board:</b> solder it straight across the FM5324's B+ and B− pads, long leg (+) on B+, with its legs cut short. When the board starts its 5 V output into a load it draws short pulses of several amps from the cell; through the breadboard's contacts the battery voltage dips below 3 V, the FM5324 takes that for an overload and stops, and its level LEDs blink. C7 supplies those pulses from right next to the board. In the breadboard's BAT+ strip it would be behind the same contacts and would not help.</li>
<li><b>Buttons:</b> drawn with two legs. On 4-leg buttons the legs are joined in pairs inside. Fit the button so that it does not join the two strips unless it is pressed, and check with a multimeter.</li>
<li><b>The probe header (J5) is not on the breadboard:</b> clip the oscilloscope directly on the TFT_SCLK strip (A, column 18, top) and the WIRE_SCLK strip (A, column 12, bottom).</li>
<li><b>Polarity:</b> the long leg (+) of an electrolytic capacitor goes in the strip, the short leg in the − rail. The banded end of the diodes is in column 33.</li>
<li><b>Insert the cell last.</b> First single chip from USB with only U1 plugged in, then two chips from two USB cables with U2 plugged in too, and only then the powerbank board and the cell.</li>
<li><b>Speaker:</b> 8 Ω, 1.5 W (20×30 mm), on the amplifier's screw terminal. Supplied from 3.3 V, the amplifier gives at most about 0.7 W.</li>
<li><b>SD module:</b> VCC goes to 5 V; the regulator on the module brings it down to 3.3 V. The pin order (GND VCC MISO MOSI SCK CS) is assumed: compare it with the print on the module. The firmware does not use the SD card yet.</li>
</ul>
</section>
<section>
<h2>Parts on the breadboards</h2>
<div class="tbl"><table><tr><th>Ref</th><th>Part</th><th>Where</th></tr>{parts}</table></div>
</section>
<section>
<h2>Wire list</h2>
<p class="hint">Fit them in order and tick them off. The ticks are kept in this browser only.</p>
<div class="tbl"><table><tr><th></th><th>Wire</th><th>From → to</th><th>Net</th></tr>
{wire_table()}
</table></div>
</section>
</div>
<script>
{data_js}
{INTERACT_JS}
</script>
"""
    return CSS + body


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    errors, nnets = verify()
    if errors:
        print("BREADBOARD DOES NOT MATCH THE SCHEMATIC:")
        for e in errors:
            print("  ", e)
        sys.exit(1)
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8", newline="\n") as f:
        f.write(page(errors, nnets))
    print(f"{nnets} nets match; {len(wires)} wires; wrote {os.path.normpath(OUT)}")


if __name__ == "__main__":
    main()
