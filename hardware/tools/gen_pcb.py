#!/usr/bin/env python3
"""Builds hardware/emu16/emu16.kicad_pcb from the netlist KiCad exports from the schematic.

Run with KiCad's bundled Python (it needs the pcbnew module):
    "%LOCALAPPDATA%/Programs/KiCad/10.0/bin/python.exe" hardware/tools/gen_pcb.py

Components, footprints, values and nets all come from emu16.net, so the board cannot drift from the
schematic. This script only adds what the schematic does not know: the project footprints, the board
outline, where each part goes (PLACE below), the copper keep-outs under the antennas, the assumed module
outlines (Dwgs.User) and the Power net class. Tracks are not generated here.
"""
import json
import os
import sys
import uuid

sys.path.insert(0, os.path.dirname(__file__))
from sexp import Q, dump, find, find_all, parse  # noqa: E402

import pcbnew  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
PRJ = os.path.normpath(os.path.join(HERE, "..", "emu16"))
SHARE = os.path.normpath(os.path.join(os.path.dirname(sys.executable), "..", "share", "kicad"))
NS = uuid.UUID("0c4b1f0e-5d1e-4c1a-9a43-6f6a9d3e2b77")


def uid(*key):
    return Q(str(uuid.uuid5(NS, "/".join(map(str, key)))))


# ── project footprints ───────────────────────────────────────────────────────────────────────────
# DevKit: the YD-ESP32-S3 boards used here, measured with calipers on both boards.
DEVKIT_ROW_SPACING = 25.05   # centre to centre of the two header rows
DEVKIT_W = 28.1              # board width
DEVKIT_LEN = 56.9            # board length without the USB connectors
DEVKIT_USB_END = 1.65        # board edge at the USB end to the centre of the nearest pin
DEVKIT_ANT_OUT = 7.0         # the ESP32 module's antenna end sticks out this far past the board edge,
DEVKIT_ANT_W = 18.0          # this wide, centred on the board's short edge


def stroke(w):
    return ["stroke", ["width", w], ["type", "solid"]]


def fp_text_prop(key, val, x, y, layer, hide=False):
    p = ["property", Q(key), Q(val), ["at", x, y, 0], ["layer", Q(layer)]]
    if hide:
        p.append(["hide", "yes"])
    p += [["uuid", uid("fp", key, val)], ["effects", ["font", ["size", 1, 1], ["thickness", 0.15]]]]
    return p


def devkit_footprint():
    """Two 1x22 female headers, DEVKIT_ROW_SPACING apart. Pad 1-22 = header J1 (pin 1 at the antenna end),
    pad 23-44 = header J3. Seen from the top of the DevKit, J1 is on the left."""
    name = "ESP32-S3-DevKitC-1_Socket"
    s = DEVKIT_ROW_SPACING
    rows = 21 * 2.54
    ant_end = DEVKIT_LEN - DEVKIT_USB_END - rows
    side = (DEVKIT_W - s) / 2
    x0, x1 = -side, s + side
    y0, y1 = -ant_end, rows + DEVKIT_USB_END
    fp = ["footprint", Q(name), ["version", 20260206], ["generator", Q("emu16_gen_pcb")], ["layer", Q("F.Cu")],
          ["descr", Q(f"ESP32-S3 DevKit (YD-ESP32-S3) on two 1x22 2.54 mm female headers, rows {s:.2f} mm apart. "
                      f"Outline is the DevKit board ({DEVKIT_W} x {DEVKIT_LEN} mm) and the module's antenna end "
                      f"({DEVKIT_ANT_W} mm wide, {DEVKIT_ANT_OUT} mm past the board); USB end at the bottom.")],
          ["tags", Q("ESP32 DevKitC socket")],
          fp_text_prop("Reference", "REF**", s / 2, y0 - 1.5, "F.SilkS"),
          fp_text_prop("Value", name, s / 2, y1 + 1.5, "F.Fab"),
          ["attr", "through_hole"]]
    # The DevKit board itself (silk + fab) sits 11.1 mm up (8.5 mm socket + 2.6 mm header plastic), so only
    # the two socket strips claim board area (courtyard); low parts and leads may sit under the DevKit.
    for layer, w in (("F.SilkS", 0.12), ("F.Fab", 0.1)):
        fp.append(["fp_rect", ["start", x0, y0], ["end", x1, y1], stroke(w),
                   ["fill", "no"], ["layer", Q(layer)], ["uuid", uid("rect", layer)]])
        fp.append(["fp_rect", ["start", s / 2 - DEVKIT_ANT_W / 2, y0 - DEVKIT_ANT_OUT], ["end", s / 2 + DEVKIT_ANT_W / 2, y0],
                   stroke(w), ["fill", "no"], ["layer", Q(layer)], ["uuid", uid("ant", layer)]])
    for col in (0, s):
        fp.append(["fp_rect", ["start", col - 1.77, -1.77], ["end", col + 1.77, rows + 1.77], stroke(0.05),
                   ["fill", "no"], ["layer", Q("F.CrtYd")], ["uuid", uid("crtyd", col)]])
    for txt, y in (("ANTENNA", 2.0), ("USB", rows - 2.0)):
        fp.append(["fp_text", "user", Q(txt), ["at", s / 2, y, 0], ["layer", Q("F.SilkS")], ["uuid", uid("t", txt)],
                   ["effects", ["font", ["size", 1, 1], ["thickness", 0.15]]]])
    for i in range(44):
        col, row = divmod(i, 22)
        shape = "rect" if i == 0 else "circle"
        fp.append(["pad", Q(str(i + 1)), "thru_hole", shape, ["at", s * col, 2.54 * row], ["size", 1.7, 1.7],
                   ["drill", 1.0], ["layers", Q("*.Cu"), Q("*.Mask")], ["remove_unused_layers", "no"],
                   ["uuid", uid("pad", i + 1)]])
    fp.append(["embedded_fonts", "no"])
    return name, fp


def footprint_head(name, descr, ref_y, val_y):
    return ["footprint", Q(name), ["version", 20260206], ["generator", Q("emu16_gen_pcb")], ["layer", Q("F.Cu")],
            ["descr", Q(descr)], fp_text_prop("Reference", "REF**", 0, ref_y, "F.SilkS"),
            fp_text_prop("Value", name, 0, val_y, "F.Fab"), ["attr", "through_hole"]]


def tht_pad(num, x, y, size, drill, shape="circle"):
    return ["pad", Q(str(num)), "thru_hole", shape, ["at", x, y], ["size", size, size], ["drill", drill],
            ["layers", Q("*.Cu"), Q("*.Mask")], ["remove_unused_layers", "no"], ["uuid", uid("pad", num, x, y)]]


def outline(fp, key, x0, y0, x1, y1, crt_pad=0.25):
    """Body outline on silk and fab, and the courtyard crt_pad outside it."""
    for layer, w, pad in (("F.SilkS", 0.12, 0.0), ("F.Fab", 0.1, 0.0), ("F.CrtYd", 0.05, crt_pad)):
        fp.append(["fp_rect", ["start", x0 - pad, y0 - pad], ["end", x1 + pad, y1 + pad], stroke(w),
                   ["fill", "no"], ["layer", Q(layer)], ["uuid", uid(key, layer)]])


def label(fp, key, txt, x, y, size=1.0):
    fp.append(["fp_text", "user", Q(txt), ["at", x, y, 0], ["layer", Q("F.SilkS")], ["uuid", uid(key, txt)],
               ["effects", ["font", ["size", size, size], ["thickness", 0.15 * size]]]])


def battery_holder_footprint():
    """1x18650 PCB holder, measured: body 77 x 21 mm (21 mm tall), two 0.6 x 1.5 mm solder tabs 72 mm apart.
    Origin at the body centre; pad 1 = + end."""
    name = "BatteryHolder_18650_1x_P72.00mm"
    # Reference and value sit inside the body outline so they stay on the board whichever way it is turned.
    fp = footprint_head(name, "1x18650 PCB holder, 77x21 mm body, 0.6x1.5 mm solder tabs 72 mm apart", -8.5, 8.5)
    outline(fp, "bt", -38.5, -10.5, 38.5, 10.5, crt_pad=0.5)
    for txt, x in (("+", -32.0), ("-", 32.0)):
        label(fp, "bt", txt, x, -6, 3)
    fp.append(tht_pad(1, -36.0, 0, 3.2, 2.0, "rect"))
    fp.append(tht_pad(2, 36.0, 0, 3.2, 2.0))
    fp.append(["embedded_fonts", "no"])
    return name, fp


def cap_radial_d5_p5_footprint():
    """5 mm electrolytic whose leads are formed to 5.0 mm (taped "A5.0" parts)."""
    name = "CP_Radial_D5.0mm_P5.00mm"
    fp = footprint_head(name, "Radial electrolytic, D5.0 mm body, leads formed to 5.00 mm pitch", -3.8, 3.8)
    fp.append(["fp_circle", ["center", 2.5, 0], ["end", 4.0, 0], stroke(0.12), ["fill", "no"], ["layer", Q("F.SilkS")], ["uuid", uid("cp", "silk")]])   # inside the pads
    fp.append(["fp_circle", ["center", 2.5, 0], ["end", 5.0, 0], stroke(0.1), ["fill", "no"], ["layer", Q("F.Fab")], ["uuid", uid("cp", "fab")]])
    fp.append(["fp_rect", ["start", -1.25, -2.85], ["end", 6.25, 2.85], stroke(0.05), ["fill", "no"], ["layer", Q("F.CrtYd")], ["uuid", uid("cp", "crt")]])
    fp.append(["fp_text", "user", Q("+"), ["at", -0.2, -2.0, 0], ["layer", Q("F.SilkS")], ["uuid", uid("cp", "plus")],
               ["effects", ["font", ["size", 1, 1], ["thickness", 0.15]]]])
    fp.append(tht_pad(1, 0, 0, 1.6, 0.8, "rect"))
    fp.append(tht_pad(2, 5.0, 0, 1.6, 0.8))
    fp.append(["embedded_fonts", "no"])
    return name, fp


PTC_D = 23.6           # Fuzetec FRX300-60F as measured: disc 23.6 mm across, 1.7 mm thick
PTC_PITCH = 10.2


def ptc_flat_footprint():
    """Fuzetec FRX300-60F (3 A hold, 60 V), bent over to lie flat: its 0.8 mm leads, 10.2 mm apart, go into
    the board and the disc lies on the -y side of them. Standing up it would be about 30 mm tall.
    Origin at pad 1."""
    name = "PTC_Disc_D23.6mm_P10.20mm_LyingFlat"
    fp = footprint_head(name, "Radial PTC resettable fuse (Fuzetec FRX300-60F), disc 23.6 mm, leads 10.2 mm apart, "
                              "bent so the disc lies flat on the -y side", 2.8, -27.5)
    r = PTC_D / 2
    cx, cy = PTC_PITCH / 2, -(1.5 + r)
    for layer, w in (("F.SilkS", 0.12), ("F.Fab", 0.1)):
        fp.append(["fp_circle", ["center", cx, cy], ["end", cx + r, cy], stroke(w), ["fill", "no"],
                   ["layer", Q(layer)], ["uuid", uid("ptc", layer)]])
    fp.append(["fp_rect", ["start", cx - r - 0.25, cy - r - 0.25], ["end", cx + r + 0.25, 1.35], stroke(0.05),
               ["fill", "no"], ["layer", Q("F.CrtYd")], ["uuid", uid("ptc", "crt")]])
    label(fp, "ptc", "PTC lies flat", cx, cy)
    fp.append(tht_pad(1, 0, 0, 2.2, 1.1, "rect"))
    fp.append(tht_pad(2, PTC_PITCH, 0, 2.2, 1.1))
    fp.append(["embedded_fonts", "no"])
    return name, fp


def slide_switch_footprint():
    """KLS7-SS06 vertical slide switch (lever pointing up from the board): three flat 0.8 x 0.4 mm legs 3.0 mm
    apart along +y, two frame tabs 11.6 mm apart, body 12 x 5.6 mm. The 1.0 mm holes also take three wires
    to a switch mounted in the case. Origin at pad 1."""
    name = "SW_Slide_KLS7-SS06_P3.00mm"
    fp = footprint_head(name, "KLS7-SS06 vertical SPDT slide switch, legs 3.0 mm apart, frame tabs 11.6 mm apart", -4.5, 10.5)
    outline(fp, "sw", -2.8, -3.0, 2.8, 9.0)
    for i in range(3):
        fp.append(tht_pad(i + 1, 0, 3.0 * i, 1.8, 1.0, "rect" if i == 0 else "circle"))
    for y in (3.0 - 5.8, 3.0 + 5.8):            # frame tabs: soldered for strength, no net
        fp.append(tht_pad("", 0, y, 1.8, 1.1))
    fp.append(["embedded_fonts", "no"])
    return name, fp


def terminal_block_footprint():
    """2-way screw terminal as measured: legs 5.0 mm apart (0.7 mm), body 8.55 mm wide, 10.4 mm deep, 19 mm
    tall; the legs are 4.4 mm from the back, so the wire entry is 6.0 mm in front of them, on the -y side.
    Origin at pad 1."""
    name = "TerminalBlock_1x02_P5.00mm_D10.4mm"
    fp = footprint_head(name, "2-way screw terminal, pitch 5.0 mm, body 8.55 x 10.4 mm, wire entry on -y", 6.0, -7.5)
    outline(fp, "tb", 2.5 - 4.275, -6.0, 2.5 + 4.275, 4.4)
    label(fp, "tb", "WIRE", 2.5, -4.5, 0.8)
    fp.append(tht_pad(1, 0, 0, 2.4, 1.2, "rect"))
    fp.append(tht_pad(2, 5.0, 0, 2.4, 1.2))
    fp.append(["embedded_fonts", "no"])
    return name, fp


PROJECT_FOOTPRINTS = (devkit_footprint, battery_holder_footprint, cap_radial_d5_p5_footprint, ptc_flat_footprint,
                      slide_switch_footprint, terminal_block_footprint)


def write_footprints():
    lib = os.path.join(PRJ, "emu16.pretty")
    os.makedirs(lib, exist_ok=True)
    names = set()
    for make in PROJECT_FOOTPRINTS:
        name, fp = make()
        names.add(name + ".kicad_mod")
        with open(os.path.join(lib, name + ".kicad_mod"), "w", encoding="utf-8", newline="\n") as f:
            f.write(dump(fp) + "\n")
    for old in set(os.listdir(lib)) - names:     # footprints this script no longer makes
        if old.endswith(".kicad_mod"):
            os.remove(os.path.join(lib, old))
    with open(os.path.join(PRJ, "fp-lib-table"), "w", encoding="utf-8", newline="\n") as f:
        f.write('(fp_lib_table\n\t(version 7)\n\t(lib (name "EMU16")(type "KiCad")(uri "${KIPRJMOD}/emu16.pretty")(options "")(descr "EMU16 footprints"))\n)\n')


def fp_path(libname):
    if libname == "EMU16":
        return os.path.join(PRJ, "emu16.pretty")
    return os.path.join(SHARE, "footprints", libname + ".pretty")


# ── placement (board-relative mm; origin = board's top-left corner) ───────────────────────────────
# Draft "console" layout: TFT in the middle of the front, D-pad left, ABXY right; the two DevKits and the
# 18650 holder on the back. Positions are footprint origins (pad 1 for most THT parts).
BOARD_W, BOARD_H = 150.0, 95.0
ORIGIN = (100.0, 50.0)          # where the board sits on the KiCad page
F, B = "F", "B"


# microSD module (42 x 24 mm) on the back: its top-left corner, and its pin 1 measured from the header
# (short) edge and from the nearest long edge, as measured. The header is at the end opposite the card slot.
SD_X, SD_Y = 108.0, 9.0
SD_PIN1_FROM_HEADER_EDGE = 3.0
SD_PIN1_FROM_SIDE = 7.0


def btn(cx, cy):
    return (cx - 3.25, cy - 2.25, 0, F)   # SW_PUSH_6mm: pad 1 at the top-left of a 6.5 x 4.5 pad grid


PLACE = {
    # back: the two DevKits on sockets, USB ends toward the board's top edge so cables clear the battery
    # (header holes in columns at x = 40.6, 65.65, 74.6 and 99.65, from y = 7 to 60.3; each DevKit's USB
    # end is 5.35 mm from the edge), and the battery holder, which sits flat, so no front THT lead may come
    # through under it (back courtyard x 39.5-117.5, y 71-93). The holder's + tab is on the left, next to
    # F1. The two screw terminals are on the back too: 19 mm tall, they stay below the 21 mm holder.
    "U1": (40.6, 60.34, 180, B),
    "U2": (74.6, 60.34, 180, B),
    "BT1": (78.5, 82.0, 180, B),                                                         # origin = body centre
    # front: display socket, D-pad left, ABXY right, power and mode switches top-left. The display is
    # landscape with its pins on the right, as the games are played: the module lies to the left of its
    # socket with its screen facing out, so its pin 1 (GND) is the top pin.
    "J1": (97.1, 23.18, 0, F),
    "SW1": btn(10, 45), "SW2": btn(20, 35), "SW3": btn(30, 45), "SW4": btn(20, 55),      # LEFT UP RIGHT DOWN
    "SW5": btn(138, 45), "SW6": btn(128, 55), "SW7": btn(128, 35), "SW8": btn(118, 45),  # A B X Y
    "SW9": (19.0, 5.0, 270, F), "SW11": (34.0, 5.0, 270, F),                             # 3 pads along -x
    # M2 holes under the display module's corner holes, for 11 mm standoffs (socket 8.5 + header plastic)
    "H5": (45.0, 17.48, 0, F), "H6": (96.1, 17.48, 0, F), "H7": (45.0, 47.48, 0, F), "H8": (96.1, 47.48, 0, F),
    "SW10": btn(136, 12),                                                                # DEBUG, top right
    # front, between U1's header rows (mostly under the TFT module, which sits ~11 mm up on its socket):
    # only low parts. From the top: gate pull-up and decoupling, the gate, its bypass jumpers, then the
    # series resistors of the three link lines U1 drives (so they sit ~2 cm from U1's pins) and of the
    # five gate outputs.
    "R11": (51.5, 6.5, 0, F),
    "C1": (51.5, 10.5, 0, F),
    "U3": (54.0, 20.0, 0, F),                                                             # SOIC-20W, origin at centre
    **{f"JP{2 + i}": (48.3 + 3.4 * i, 28.6, 0, F) for i in range(5)},
    "R4": (48.0, 32.0, 0, F), "R2": (48.0, 35.5, 0, F), "R1": (48.0, 39.0, 0, F),         # CS, MOSI, SCLK
    **{f"R{6 + i}": (49.0, 42.5 + 3.5 * i, 0, F) for i in range(5)},   # clear of the M2 hole H7
    # front, in the gap between the two DevKits: the series resistors of the two link lines U2 drives,
    # standing next to U2's pins (pad 2 = U2 side at the bottom), and the PPU_EN sense resistor
    "R3": (68.5, 37.44, 270, F), "R5": (71.7, 32.34, 270, F),                             # MISO, READY
    "R17": (70.1, 60.4, 90, F),
    # front, between U2's header rows: PPU_EN pull-down and the role strap
    "R15": (78.0, 55.5, 0, F), "R16": (96.8, 51.8, 180, F),                             # R16 below H8
    # front, lower right (clear of the battery): amplifier socket at the edge, and its supply in a column
    # to the left of where the amplifier module lies, so nothing tall is under the module. The module lies
    # to the left of its socket, components up, so its pin 1 (LRC) is the lower pin.
    "J2": (146.0, 79.24, 180, F),
    "U4": (120.6, 62.0, 270, F),
    "C2": (119.8, 74.0, 0, F), "C3": (119.8, 80.5, 0, F), "C4": (120.5, 88.5, 0, F), "C5": (131.0, 86.0, 0, F),
    # front, lower left (clear of the battery): power input and switch, diodes, common-5V jumper, battery
    # terminal with fuse and reverse-polarity diode, sense divider, test header
    "Q1": (7.0, 59.5, 0, F), "R14": (12.0, 60.5, 0, F),                                 # power switch MOSFET
    "J3": (6.5, 66.0, 270, B),                                                            # back, wire entry to the left edge
    "D1": (14.5, 68.0, 0, F), "D2": (14.5, 73.0, 0, F),
    "JP1": (28.5, 69.0, 0, F),
    "J4": (6.5, 77.4, 270, B),
    "R12": (14.5, 80.0, 0, F), "R13": (14.5, 85.0, 0, F), "C6": (14.5, 90.0, 0, F),
    # F1: leads just above the battery area (and below the antenna keep-out); the disc is bent over to lie
    # flat on the front, over the battery, clear of the holder's + tab. Pad 1 (cell side) on the right.
    "F1": (65.1, 69.2, 180, F),
    "D3": (24.0, 90.0, 0, F),
    "C7": (30.0, 78.0, 0, F),                                                             # battery bulk cap, near J4
    "J5": (27.0, 64.0, 90, F),
    # front, top left, clear of the D-pad: the FM5324 minimum-load footprint (not fitted)
    "R18": (10.0, 24.0, 0, F),
    # back, top right: the microSD module lies flat on J6 (straight header), 11 mm up, with its card slot
    # at the right edge. Its header end rests on J6, the slot end on M2 standoffs in H9/H10.
    "J6": (SD_X + SD_PIN1_FROM_HEADER_EDGE, SD_Y + SD_PIN1_FROM_SIDE, 0, B),
    "H9": (SD_X + 42.0 - 1.8, SD_Y + 1.8, 0, B), "H10": (SD_X + 42.0 - 1.8, SD_Y + 24.0 - 1.8, 0, B),
    # M3 mounting holes, 4.5 mm in from each corner
    "H1": (4.5, 4.5, 0, F), "H2": (145.5, 4.5, 0, F), "H3": (4.5, 90.5, 0, F), "H4": (145.5, 90.5, 0, F),
}

# Copper keep-out under each DevKit's antenna: the board end, 1.9 mm past pin 1, and the module's antenna
# end 7 mm beyond it, up to 69.25 mm (the battery holder starts at 71.5). No tracks, vias or fill on either
# layer. It starts just below R10. Polygons in board mm. U1's has a notch for F1's BAT+ lead (pad 2 at
# x 54.9, y 69.2), which lies under the tip of the antenna, and for its track out toward the battery side:
# the radio is not used, and F1 cannot move clear (the gap between the two keep-outs is narrower than F1).
ANTENNA_KEEPOUT = [
    [(42.4, 58.0), (64.2, 58.0), (64.2, 69.5), (56.6, 69.5), (56.6, 67.6), (53.2, 67.6), (53.2, 69.5), (42.4, 69.5)],
    [(76.4, 58.0), (98.2, 58.0), (98.2, 69.5), (76.4, 69.5)],
]

# Where the plugged-in modules lie, drawn on Dwgs.User so placement can be judged by eye (measured sizes;
# DRC does not use them).
MODULE_OUTLINES = [
    ("TFT module 35 x 56.1, 11 mm up", 42.5, 14.98, 98.6, 49.98),
    ("TFT visible area 43.8 x 33.8", 50.4, 15.38, 94.2, 49.58),
    ("Amplifier module 18.8 x 17.6", 129.5, 62.82, 148.3, 80.42),
    ("SD module 42 x 24 (back, flat, 11 mm up; card slot at the edge)", SD_X, SD_Y, SD_X + 42.0, SD_Y + 24.0),
]

# Net classes (net names as in the netlist). The battery path carries the cell's start-up pulses; GND is
# left to the copper pours on both layers, so the autorouter is told to skip it.
DEFAULT_TRACK = 0.25
NETCLASSES = [
    {"name": "Battery", "track_width": 1.5, "clearance": 0.2, "via_diameter": 1.2, "via_drill": 0.6, "priority": 0},
    {"name": "GND", "track_width": 0.8, "clearance": 0.2, "via_diameter": 1.0, "via_drill": 0.5, "priority": 1},
    {"name": "Power", "track_width": 0.8, "clearance": 0.2, "via_diameter": 1.0, "via_drill": 0.5, "priority": 2},
]
NETCLASS_PATTERNS = [("Battery", "*BAT+"), ("Battery", "*BAT_RAW"), ("GND", "*/GND"),
                     ("Power", "*5V_*"), ("Power", "*5V_IN"), ("Power", "*+3V3*")]


# ── netlist ──────────────────────────────────────────────────────────────────────────────────────
def read_netlist(path):
    root = parse(open(path, encoding="utf-8").read())[0]
    comps = {}
    for c in find_all(find(root, "components"), "comp"):
        ref = str(find(c, "ref")[1])
        comps[ref] = dict(value=str(find(c, "value")[1]), footprint=str(find(c, "footprint")[1]),
                          tstamp=str(find(c, "tstamps")[1]),
                          dnp=any(str(find(pr, "name")[1]) == "dnp" for pr in find_all(c, "property")))
    nets = {}
    for n in find_all(find(root, "nets"), "net"):
        name = str(find(n, "name")[1])
        for node in find_all(n, "node"):
            nets[(str(find(node, "ref")[1]), str(find(node, "pin")[1]))] = name
    return comps, nets


def mm(x, y):
    return pcbnew.VECTOR2I(pcbnew.FromMM(ORIGIN[0] + x), pcbnew.FromMM(ORIGIN[1] + y))


def build():
    comps, pin_nets = read_netlist(os.path.join(PRJ, "emu16.net"))
    unplaced = sorted(set(comps) - set(PLACE))
    unknown = sorted(set(PLACE) - set(comps))
    assert not unplaced and not unknown, (unplaced, unknown)

    board = pcbnew.NewBoard(os.path.join(PRJ, "emu16.kicad_pcb"))
    netobj = {}
    for name in sorted(set(pin_nets.values())):
        n = pcbnew.NETINFO_ITEM(board, name)
        board.Add(n)
        netobj[name] = n

    for ref in sorted(comps):
        c = comps[ref]
        lib, name = c["footprint"].split(":", 1)
        fp = pcbnew.FootprintLoad(fp_path(lib), name)
        assert fp is not None, c["footprint"]
        fp.SetFPID(pcbnew.LIB_ID(lib, name))
        fp.SetReference(ref)
        fp.SetValue(c["value"])
        fp.SetDNP(c["dnp"])   # footprint on the board, part not fitted
        fp.SetPath(pcbnew.KIID_PATH("/" + c["tstamp"]))
        if hasattr(fp, "SetSheetname"):
            fp.SetSheetname("/")
            fp.SetSheetfile("emu16.kicad_sch")
        x, y, rot, side = PLACE[ref]
        board.Add(fp)
        fp.SetPosition(mm(x, y))
        fp.SetOrientationDegrees(rot)
        if side == B:
            fp.Flip(fp.GetPosition(), pcbnew.FLIP_DIRECTION_LEFT_RIGHT)
        if ref.startswith("H"):
            fp.Reference().SetVisible(False)   # a mounting hole needs no label; at a corner it would be clipped
        pads_seen = set()
        for pad in fp.Pads():
            num = pad.GetNumber()
            pads_seen.add(num)
            net = pin_nets.get((ref, num))
            if net:
                pad.SetNet(netobj[net])
        missing = {p for (r, p) in pin_nets if r == ref} - pads_seen
        assert not missing, (ref, "pins without a pad", missing)

    edge = pcbnew.PCB_SHAPE(board)
    edge.SetShape(pcbnew.SHAPE_T_RECT)
    edge.SetStart(mm(0, 0))
    edge.SetEnd(mm(BOARD_W, BOARD_H))
    edge.SetLayer(pcbnew.Edge_Cuts)
    edge.SetWidth(pcbnew.FromMM(0.1))
    board.Add(edge)

    for i, poly in enumerate(ANTENNA_KEEPOUT):
        zone = pcbnew.ZONE(board)
        zone.SetIsRuleArea(True)
        zone.SetZoneName(f"Antenna {i + 1}: no copper")
        zone.SetDoNotAllowZoneFills(True)
        zone.SetDoNotAllowTracks(True)
        zone.SetDoNotAllowVias(True)
        zone.SetDoNotAllowPads(False)
        zone.SetDoNotAllowFootprints(False)
        layers = pcbnew.LSET()
        layers.AddLayer(pcbnew.F_Cu)
        layers.AddLayer(pcbnew.B_Cu)
        zone.SetLayerSet(layers)
        outline = zone.Outline()
        outline.NewOutline()
        for x, y in poly:
            outline.Append(mm(x, y))
        board.Add(zone)

    for label, x1, y1, x2, y2 in MODULE_OUTLINES:
        box = pcbnew.PCB_SHAPE(board)
        box.SetShape(pcbnew.SHAPE_T_RECT)
        box.SetStart(mm(x1, y1))
        box.SetEnd(mm(x2, y2))
        box.SetLayer(pcbnew.Dwgs_User)
        box.SetWidth(pcbnew.FromMM(0.15))
        board.Add(box)
        text = pcbnew.PCB_TEXT(board)
        text.SetText(label)
        text.SetLayer(pcbnew.Dwgs_User)
        text.SetTextSize(pcbnew.VECTOR2I(pcbnew.FromMM(1.0), pcbnew.FromMM(1.0)))
        text.SetTextThickness(pcbnew.FromMM(0.15))
        text.SetHorizJustify(pcbnew.GR_TEXT_H_ALIGN_LEFT)
        text.SetPosition(mm(x1 + 1.0, y1 + 1.5))
        board.Add(text)

    ds = board.GetDesignSettings()
    ds.m_TrackMinWidth = pcbnew.FromMM(0.2)
    ds.m_MinClearance = pcbnew.FromMM(0.2)
    ds.m_MinThroughDrill = pcbnew.FromMM(0.3)
    ds.m_ViasMinSize = pcbnew.FromMM(0.6)
    ds.m_HoleToHoleMin = pcbnew.FromMM(0.5)
    ds.m_CopperEdgeClearance = pcbnew.FromMM(0.5)

    board.Save(os.path.join(PRJ, "emu16.kicad_pcb"))
    print("wrote", os.path.join(PRJ, "emu16.kicad_pcb"), f"({len(comps)} footprints, {len(netobj)} nets)")


def write_netclasses():
    """Writes the net classes and their net-name patterns to the project file (KiCad keeps net classes
    there, not in the board). Everything else in the file is left as it is."""
    path = os.path.join(PRJ, "emu16.kicad_pro")
    pro = json.load(open(path, encoding="utf-8"))
    ns = pro.setdefault("net_settings", {})
    classes = ns.setdefault("classes", [])
    default = next((c for c in classes if c.get("name") == "Default"), {"name": "Default"})
    default["track_width"] = DEFAULT_TRACK
    names = {c["name"] for c in NETCLASSES}
    ns["classes"] = [default] + [dict(default, **c) for c in NETCLASSES] + \
        [c for c in classes if c.get("name") not in names | {"Default"}]
    ns["netclass_patterns"] = [{"netclass": c, "pattern": p} for c, p in NETCLASS_PATTERNS]
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(pro, f, indent=2, ensure_ascii=False)
        f.write("\n")


if __name__ == "__main__":
    # Once tracks are routed the board file is the source: never build over it.
    out = os.path.join(PRJ, "emu16.kicad_pcb")
    if os.path.exists(out) and "(segment" in open(out, encoding="utf-8").read() and "--force" not in sys.argv:
        sys.exit("emu16.kicad_pcb has routed tracks; it is a source file now (pass --force to overwrite it)")
    write_footprints()
    write_netclasses()
    build()
