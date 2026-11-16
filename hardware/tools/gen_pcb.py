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
DEVKIT_ROW_SPACING = 25.40   # Espressif PCB drawing; verify on both boards with calipers
DEVKIT_LEN = 62.74           # board length, Espressif PCB drawing


def stroke(w):
    return ["stroke", ["width", w], ["type", "solid"]]


def fp_text_prop(key, val, x, y, layer, hide=False):
    p = ["property", Q(key), Q(val), ["at", x, y, 0], ["layer", Q(layer)]]
    if hide:
        p.append(["hide", "yes"])
    p += [["uuid", uid("fp", key, val)], ["effects", ["font", ["size", 1, 1], ["thickness", 0.15]]]]
    return p


def devkit_footprint():
    """Two 1x22 female headers, 25.4 mm apart. Pad 1-22 = header J1 (pin 1 at the antenna end),
    pad 23-44 = header J3. Seen from the top of the DevKit, J1 is on the left."""
    name = "ESP32-S3-DevKitC-1_Socket"
    s = DEVKIT_ROW_SPACING
    rows = 21 * 2.54
    end_margin = (DEVKIT_LEN - rows) / 2
    x0, x1 = -1.6, s + 1.6
    y0, y1 = -end_margin, rows + end_margin
    fp = ["footprint", Q(name), ["version", 20260206], ["generator", Q("emu16_gen_pcb")], ["layer", Q("F.Cu")],
          ["descr", Q("ESP32-S3-DevKitC-1 on two 1x22 2.54 mm female headers, rows 25.40 mm apart. "
                      "Outline is the DevKit board (62.74 mm long); USB end at the bottom.")],
          ["tags", Q("ESP32 DevKitC socket")],
          fp_text_prop("Reference", "REF**", s / 2, y0 - 1.5, "F.SilkS"),
          fp_text_prop("Value", name, s / 2, y1 + 1.5, "F.Fab"),
          ["attr", "through_hole"]]
    # The DevKit board itself (silk + fab) sits ~8.5 mm up on the sockets, so only the two socket
    # strips claim board area (courtyard); low parts and leads may sit under the DevKit.
    for layer, w in (("F.SilkS", 0.12), ("F.Fab", 0.1)):
        fp.append(["fp_rect", ["start", x0, y0], ["end", x1, y1], stroke(w),
                   ["fill", "no"], ["layer", Q(layer)], ["uuid", uid("rect", layer)]])
    for col in (0, s):
        fp.append(["fp_rect", ["start", col - 1.77, -1.77], ["end", col + 1.77, rows + 1.77], stroke(0.05),
                   ["fill", "no"], ["layer", Q("F.CrtYd")], ["uuid", uid("crtyd", col)]])
    for txt, y in (("ANTENNA", y0 + 2.5), ("USB", y1 - 2.5)):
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


def battery_holder_footprint():
    """Generic 1x18650 PCB holder (the seller's "1x PCB type" 18650 holder): body 78 x 21 mm, two 2 mm wide tab
    pins 72 mm apart. Origin at the body centre; pad 1 = + end."""
    name = "BatteryHolder_18650_1x_P72.00mm"
    # Reference and value sit inside the body outline so they stay on the board whichever way it is turned.
    fp = footprint_head(name, "1x18650 PCB holder, 78x21 mm body, solder tabs 72 mm apart (2 mm wide, round hole)", -8.5, 8.5)
    for layer, w, pad in (("F.SilkS", 0.12, 0.0), ("F.Fab", 0.1, 0.0), ("F.CrtYd", 0.05, 0.5)):
        fp.append(["fp_rect", ["start", -39 - pad, -10.5 - pad], ["end", 39 + pad, 10.5 + pad], stroke(w),
                   ["fill", "no"], ["layer", Q(layer)], ["uuid", uid("bt", layer)]])
    for txt, x in (("+", -32.0), ("-", 32.0)):
        fp.append(["fp_text", "user", Q(txt), ["at", x, -6, 0], ["layer", Q("F.SilkS")], ["uuid", uid("bt", txt)],
                   ["effects", ["font", ["size", 3, 3], ["thickness", 0.4]]]])
    fp.append(tht_pad(1, -36.0, 0, 3.6, 2.3, "rect"))
    fp.append(tht_pad(2, 36.0, 0, 3.6, 2.3))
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


def ptc_radial_footprint():
    """Fuzetec FRK300-60F (3 A hold, 60 V): body at most 16.5 mm wide, 3.0 mm thick and 21.2 mm tall, straight
    20 AWG leads 5.1 mm apart. Origin at pad 1; the body is centred between the pads."""
    name = "PTC_Radial_W16.5mm_T3.0mm_P5.10mm"
    fp = footprint_head(name, "Radial PTC resettable fuse, body 16.5 x 3.0 mm, leads 5.10 mm apart (Fuzetec FRK300-60F)", -2.8, 2.8)
    x0, x1 = 2.55 - 8.25, 2.55 + 8.25
    for layer, w, pad in (("F.SilkS", 0.12, 0.0), ("F.Fab", 0.1, 0.0), ("F.CrtYd", 0.05, 0.25)):
        fp.append(["fp_rect", ["start", x0 - pad, -1.5 - pad], ["end", x1 + pad, 1.5 + pad], stroke(w),
                   ["fill", "no"], ["layer", Q(layer)], ["uuid", uid("ptc", layer)]])
    fp.append(tht_pad(1, 0, 0, 2.0, 1.0, "rect"))
    fp.append(tht_pad(2, 5.1, 0, 2.0, 1.0))
    fp.append(["embedded_fonts", "no"])
    return name, fp


def write_footprints():
    lib = os.path.join(PRJ, "emu16.pretty")
    os.makedirs(lib, exist_ok=True)
    for name, fp in (devkit_footprint(), battery_holder_footprint(), cap_radial_d5_p5_footprint(), ptc_radial_footprint()):
        with open(os.path.join(lib, name + ".kicad_mod"), "w", encoding="utf-8", newline="\n") as f:
            f.write(dump(fp) + "\n")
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


def btn(cx, cy):
    return (cx - 3.25, cy - 2.25, 0, F)   # SW_PUSH_6mm: pad 1 at the top-left of a 6.5 x 4.5 pad grid


PLACE = {
    # back: the two DevKits on sockets, USB ends at the board's top edge so cables clear the battery
    # (header holes in columns at x = 40.6, 66, 74.6 and 100, from y = 7 to 60.3), and the battery
    # holder, which sits flat, so no front THT lead may come through under it (back courtyard
    # x 38.9-118.2, y 70.8-93.2). The holder's + tab is on the left, next to F1 and J4.
    "U1": (40.6, 60.34, 180, B),
    "U2": (74.6, 60.34, 180, B),
    "BT1": (78.5, 82.0, 180, B),                                                         # origin = body centre
    # front: display socket, D-pad left, ABXY right, power and mode switches top-left
    "J1": (44.0, 24.0, 0, F),
    "SW1": btn(10, 45), "SW2": btn(20, 35), "SW3": btn(30, 45), "SW4": btn(20, 55),      # LEFT UP RIGHT DOWN
    "SW5": btn(138, 45), "SW6": btn(128, 55), "SW7": btn(128, 35), "SW8": btn(118, 45),  # A B X Y
    "SW9": (16.0, 5.0, 270, F), "SW11": (30.0, 5.0, 270, F),                             # 3 pads along x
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
    **{f"R{6 + i}": (48.0, 42.5 + 3.5 * i, 0, F) for i in range(5)},
    # front, in the gap between the two DevKits: the series resistors of the two link lines U2 drives,
    # standing next to U2's pins (pad 2 = U2 side at the bottom), and the PPU_EN sense resistor
    "R3": (68.5, 37.44, 270, F), "R5": (71.7, 32.34, 270, F),                             # MISO, READY
    "R17": (70.1, 60.4, 90, F),
    # front, between U2's header rows: PPU_EN pull-down and the role strap
    "R15": (78.0, 54.0, 0, F), "R16": (97.5, 46.5, 180, F),
    # front, lower right (clear of the battery): amplifier socket at the edge, and its supply in a column
    # to the left of where the amplifier module lies, so nothing tall is under the module
    "J2": (146.0, 64.0, 0, F),
    "U4": (120.6, 62.0, 270, F),
    "C2": (119.8, 74.0, 0, F), "C3": (119.8, 80.5, 0, F), "C4": (120.5, 88.5, 0, F), "C5": (131.0, 86.0, 0, F),
    # front, lower left (clear of the battery): power input and switch, diodes, common-5V jumper, battery
    # terminal with fuse and reverse-polarity diode, sense divider, test header
    "Q1": (7.0, 59.5, 0, F), "R14": (12.0, 60.5, 0, F),                                 # power switch MOSFET
    "J3": (6.5, 66.0, 270, F),                                                           # wire entry to the left edge
    "D1": (14.5, 68.0, 0, F), "D2": (14.5, 73.0, 0, F),
    "JP1": (28.5, 69.0, 0, F),
    "J4": (6.5, 77.4, 270, F),
    "R12": (14.5, 80.0, 0, F), "R13": (14.5, 85.0, 0, F), "C6": (14.5, 90.0, 0, F),
    # pad 1 (cell side) on the right; the 16.5 mm wide body reaches over the battery area, its leads do not
    "F1": (37.1, 77.5, 180, F),
    "D3": (24.0, 90.0, 0, F),
    "J5": (27.0, 64.0, 90, F),
    "J6": (146.0, 13.0, 0, B),                                                           # microSD module socket, back right edge
    # M3 mounting holes, 4.5 mm in from each corner
    "H1": (4.5, 4.5, 0, F), "H2": (145.5, 4.5, 0, F), "H3": (4.5, 90.5, 0, F), "H4": (145.5, 90.5, 0, F),
}

# Copper keep-out under each DevKit's antenna (module end, 4.7 mm past pin 1): no tracks, vias or fill on
# either layer. x1, y1, x2, y2 in board mm.
ANTENNA_KEEPOUT = [(42.4, 57.6, 64.2, 70.5), (76.4, 57.6, 98.2, 70.5)]

# Where the plugged-in modules are assumed to lie, drawn on Dwgs.User so placement can be judged by eye.
# None of these sizes is measured yet; DRC does not use them.
MODULE_OUTLINES = [
    ("TFT module (assumed 35x58, measure)", 41.5, 15.4, 99.5, 50.4),
    ("Amplifier module (assumed 19.5x18, measure)", 127.8, 62.6, 147.3, 80.6),
    ("SD module, on the back, if it lies flat (assumed 42x24, measure)", 105.3, 7.35, 147.3, 31.35),
]

# Wide tracks for the supply nets when the board is routed (net names as in the netlist).
POWER_NETCLASS = {"name": "Power", "track_width": 0.8, "clearance": 0.25, "via_diameter": 1.0, "via_drill": 0.5}
POWER_PATTERNS = ["*5V_*", "*BAT+", "*BAT_RAW", "*+3V3*", "*/GND"]


# ── netlist ──────────────────────────────────────────────────────────────────────────────────────
def read_netlist(path):
    root = parse(open(path, encoding="utf-8").read())[0]
    comps = {}
    for c in find_all(find(root, "components"), "comp"):
        ref = str(find(c, "ref")[1])
        comps[ref] = dict(value=str(find(c, "value")[1]), footprint=str(find(c, "footprint")[1]),
                          tstamp=str(find(c, "tstamps")[1]))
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

    for i, (x1, y1, x2, y2) in enumerate(ANTENNA_KEEPOUT):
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
        for x, y in ((x1, y1), (x2, y1), (x2, y2), (x1, y2)):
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
    """Adds the Power net class and its net-name patterns to the project file (KiCad keeps net classes
    there, not in the board). Everything else in the file is left as it is."""
    path = os.path.join(PRJ, "emu16.kicad_pro")
    pro = json.load(open(path, encoding="utf-8"))
    ns = pro.setdefault("net_settings", {})
    classes = ns.setdefault("classes", [])
    default = next((c for c in classes if c.get("name") == "Default"), {})
    power = dict(default, priority=0, **POWER_NETCLASS)
    ns["classes"] = [c for c in classes if c.get("name") != POWER_NETCLASS["name"]] + [power]
    ns["netclass_patterns"] = [{"netclass": POWER_NETCLASS["name"], "pattern": p} for p in POWER_PATTERNS]
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(pro, f, indent=2, ensure_ascii=False)
        f.write("\n")


if __name__ == "__main__":
    write_footprints()
    write_netclasses()
    build()
