#!/usr/bin/env python3
"""Generates hardware/emu16/emu16.kicad_sch (and the project symbol library) from the netlist below.

Every pin of every part is listed explicitly: a net name, or NC for an intentionally unconnected pin.
Each connected pin gets a short wire stub and a net label; KiCad joins pins that share a label.

Usage: python gen_schematic.py [kicad_share_dir]   (or set KICAD_SHARE)
"""
import copy
import os
import sys
import uuid

sys.path.insert(0, os.path.dirname(__file__))
from sexp import Q, dump, find, find_all, parse  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "..", "emu16")
# The command-line argument is read only when this file is run directly: check_netlist.py imports it and
# has its own argument.
SHARE = (sys.argv[1] if __name__ == "__main__" and len(sys.argv) > 1 else
         os.environ.get("KICAD_SHARE", os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "KiCad",
                                                    "10.0", "share", "kicad")))
PROJECT = "emu16"
NC = None
STUB = 2.54
NS = uuid.UUID("6f1d3c2a-8a54-4c55-9a7e-2b8f0f4a1e10")


def uid(*key):
    return Q(str(uuid.uuid5(NS, "/".join(map(str, key)))))


ROOT = uid("root")


def font(size=1.27, bold=False):
    f = ["font", ["size", size, size]]
    if bold:
        f.append(["bold", "yes"])
    return f


def effects(size=1.27, justify=None, hide=False, bold=False):
    e = ["effects", font(size, bold)]
    if justify:
        e.append(["justify"] + justify.split())
    return e


# ── symbol libraries ─────────────────────────────────────────────────────────────────────────────
_libs = {}


def stock(lib, name):
    """A stock symbol, flattened (derived symbols merged into their parent) and renamed to lib:name."""
    if lib not in _libs:
        path = os.path.join(SHARE, "symbols", lib + ".kicad_sym")
        _libs[lib] = {s[1]: s for s in find_all(parse(open(path, encoding="utf-8").read())[0], "symbol")}
    child = _libs[lib][name]
    ext = find(child, "extends")
    if ext:
        base = copy.deepcopy(_libs[lib][ext[1]])
        props = [copy.deepcopy(p) for p in find_all(child, "property")]
        body = [x for x in base[2:] if not (isinstance(x, list) and x[0] == "property")]
        node = ["symbol", Q(f"{lib}:{name}")]
        for x in body:
            if isinstance(x, list) and x[0] == "symbol":
                x[1] = Q(str(x[1]).replace(str(ext[1]), name, 1))
        # keep the base's flags in order, then the child's properties, then the units
        flags = [x for x in body if not (isinstance(x, list) and x[0] == "symbol")]
        units = [x for x in body if isinstance(x, list) and x[0] == "symbol"]
        node += flags + props + units
    else:
        node = copy.deepcopy(child)
        node[1] = Q(f"{lib}:{name}")
    return node


def pin_def(num, name, etype, x, y, ang, length=2.54):
    return ["pin", etype, "line", ["at", x, y, ang], ["length", length],
            ["name", Q(name), effects()], ["number", Q(str(num)), effects()]]


def prop(key, val, x=0, y=0, hide=False, justify=None):
    p = ["property", Q(key), Q(val), ["at", x, y, 0]]
    if hide:
        p.append(["hide", "yes"])
    p.append(effects(justify=justify))
    return p


def custom(name, ref, value, desc, pins, w, top, bottom, left_x, right_x=None):
    """A rectangle symbol. pins = [(num, name, etype, side, y)], side L/R."""
    body = ["symbol", Q(f"{name}_0_1"),
            ["rectangle", ["start", left_x + 2.54, top], ["end", (right_x or -left_x) - 2.54, bottom],
             ["stroke", ["width", 0.254], ["type", "default"]], ["fill", ["type", "background"]]]]
    pl = ["symbol", Q(f"{name}_1_1")]
    for num, pname, et, side, y in pins:
        if side == "L":
            pl.append(pin_def(num, pname, et, left_x, y, 0))
        else:
            pl.append(pin_def(num, pname, et, right_x or -left_x, y, 180))
    return ["symbol", Q(name), ["pin_names", ["offset", 1.016]], ["exclude_from_sim", "no"],
            ["in_bom", "yes"], ["on_board", "yes"],
            prop("Reference", ref, 0, top + 1.27), prop("Value", value, 0, bottom - 1.27),
            prop("Footprint", "", hide=True), prop("Datasheet", "", hide=True),
            prop("Description", desc, hide=True), body, pl, ["embedded_fonts", "no"]]


J1_ORDER = ["3V3", "3V3", "RST", "IO4", "IO5", "IO6", "IO7", "IO15", "IO16", "IO17", "IO18", "IO8", "IO3",
            "IO46", "IO9", "IO10", "IO11", "IO12", "IO13", "IO14", "5V", "GND"]
J3_ORDER = ["GND", "TX", "RX", "IO1", "IO2", "IO42", "IO41", "IO40", "IO39", "IO38", "IO37", "IO36", "IO35",
            "IO0", "IO45", "IO48", "IO47", "IO21", "IO20", "IO19", "GND", "GND"]


def devkit_symbol():
    pins = []
    for i, n in enumerate(J1_ORDER):
        et = "passive" if n in ("3V3", "5V", "GND", "RST") else "bidirectional"
        pins.append((i + 1, n, et, "L", 26.67 - 2.54 * i))
    for i, n in enumerate(J3_ORDER):
        et = "passive" if n in ("GND", "TX", "RX") else "bidirectional"
        pins.append((23 + i, n, et, "R", 26.67 - 2.54 * i))
    return custom("ESP32-S3-DevKitC-1", "U", "ESP32-S3-DevKitC-1",
                  "ESP32-S3-DevKitC-1 (N16R8) in two 1x22 sockets. Pins 1-22 = header J1, 23-44 = header J3.",
                  pins, 0, 29.21, -29.21, -15.24)


TFT_PINS = ["GND", "VCC", "SCL", "SDA", "RES", "DC", "CS", "BLK"]
AMP_PINS = ["LRC", "BCLK", "DIN", "GAIN", "SD", "GND", "VIN"]
SD_PINS = ["GND", "VCC", "MISO", "MOSI", "SCK", "CS"]


def module_symbol(name, ref, value, desc, names, inputs):
    pins = []
    top = 1.27 * (len(names) - 1)
    top -= top % 2.54
    for i, n in enumerate(names):
        pins.append((i + 1, n, "input" if n in inputs else "passive", "L", top - 2.54 * i))
    return custom(name, ref, value, desc, pins, 0, top + 2.54, top - 2.54 * len(names), -7.62, 7.62)


def gate_symbol():
    """74HC245 body and pinout, wired one way here (DIR fixed A->B): A side are inputs, B side 3-state outputs."""
    s = stock("74xx", "74HC245")
    s[1] = Q("SN74LVC245A")
    for u in find_all(s, "symbol"):
        u[1] = Q(str(u[1]).replace("74HC245", "SN74LVC245A"))
        for p in find_all(u, "pin"):
            name = str(find(p, "name")[1])
            if name.startswith("A") and name[1:].isdigit():
                p[1] = "input"
            elif name.startswith("B"):
                p[1] = "tri_state"
    for p in find_all(s, "property"):
        if p[1] == "Value":
            p[2] = Q("SN74LVC245ADWR")
        elif p[1] == "Description":
            p[2] = Q("Octal bus transceiver, 3-state, 1.65-3.6 V (LVC), used as a one-way A->B buffer")
        elif p[1] == "Datasheet":
            p[2] = Q("https://www.ti.com/lit/ds/symlink/sn74lvc245a.pdf")
    return s


CUSTOM = {
    "EMU16:ESP32-S3-DevKitC-1": devkit_symbol(),
    "EMU16:SN74LVC245A": gate_symbol(),
    "EMU16:TFT_ST7735_1.8in": module_symbol(
        "TFT_ST7735_1.8in", "J", "TFT 1.8in ST7735", "128x160 SPI TFT module on a 1x08 socket. Pin order as on the breadboard model; verify on the module.",
        TFT_PINS, {"SCL", "SDA", "RES", "DC", "CS"}),
    "EMU16:MAX98357A_Module": module_symbol(
        "MAX98357A_Module", "J", "MAX98357A", "I2S class-D amplifier breakout (Adafruit pin order) on a 1x07 socket.",
        AMP_PINS, {"LRC", "BCLK", "DIN"}),
    "EMU16:MicroSD_Module": module_symbol(
        "MicroSD_Module", "J", "microSD", "SPI microSD module on a 1x06 socket (5 V in, onboard 3.3 V regulator and "
        "level shifter). Pin order assumed GND VCC MISO MOSI SCK CS; verify on the module.",
        SD_PINS, {"MOSI", "SCK", "CS"}),
}

STOCK = [("Regulator_Linear", "LD1117V33"), ("Device", "R"), ("Device", "C"),
         ("Device", "C_Polarized"), ("Device", "D_Schottky"), ("Device", "Battery_Cell"), ("Switch", "SW_Push"),
         ("Switch", "SW_SPDT"), ("Transistor_FET", "AO3401A"), ("power", "PWR_FLAG"), ("Connector_Generic", "Conn_01x02"),
         ("Connector_Generic", "Conn_01x04"), ("Device", "Polyfuse"), ("Jumper", "Jumper_2_Open"),
         ("Jumper", "SolderJumper_2_Open"), ("Mechanical", "MountingHole")]

LIBSYMS = {f"{l}:{n}": stock(l, n) for l, n in STOCK}
for k, v in CUSTOM.items():
    node = copy.deepcopy(v)
    node[1] = Q(k)
    LIBSYMS[k] = node


def pins_of(lib_id):
    out = {}
    for u in find_all(LIBSYMS[lib_id], "symbol"):
        for p in find_all(u, "pin"):
            at = find(p, "at")
            out[str(find(p, "number")[1])] = (float(at[1]), float(at[2]), int(float(at[3])))
    return out


# ── parts: (ref, lib_id, value, footprint, x, y, {pin: net}) ──────────────────────────────────────
FP_R = "Resistor_THT:R_Axial_DIN0207_L6.3mm_D2.5mm_P10.16mm_Horizontal"
FP_R1W = "Resistor_THT:R_Axial_DIN0414_L11.9mm_D4.5mm_P15.24mm_Horizontal"
FP_C = "Capacitor_THT:C_Disc_D5.0mm_W2.5mm_P5.00mm"
FP_CP5 = "EMU16:CP_Radial_D5.0mm_P5.00mm"      # 10u, leads formed to 5.0 mm
FP_CP10 = "Capacitor_THT:CP_Radial_D8.0mm_P5.00mm"   # 470u, 8x11
FP_D = "Diode_THT:D_DO-41_SOD81_P10.16mm_Horizontal"
FP_BTN = "Button_Switch_THT:SW_PUSH_6mm"
FP_TERM2 = "EMU16:TerminalBlock_1x02_P5.00mm_D10.4mm"   # 2-way screw terminal, 5.0 mm pitch (measured)
FP_SLIDE = "EMU16:SW_Slide_KLS7-SS06_P3.00mm"   # KLS7-SS06 slide switch, or 3 wires to a case-mounted one
FP_DEVKIT = "EMU16:ESP32-S3-DevKitC-1_Socket"
FP_SJ = "Jumper:SolderJumper-2_P1.3mm_Open_RoundedPad1.0x1.5mm"
FP_HOLE = "MountingHole:MountingHole_3.2mm_M3"
FP_HOLE_M2 = "MountingHole:MountingHole_2.2mm_M2"

U1 = {1: "+3V3", 2: "+3V3", 3: NC, 4: "BTN_LEFT", 5: "BTN_UP", 6: "BTN_RIGHT", 7: "BTN_DOWN", 8: "BTN_A",
      9: "BTN_B", 10: "BTN_X", 11: "BTN_Y", 12: "U1_IO8", 13: "I2S_DIN", 14: NC, 15: "U1_IO9", 16: "U1_IO10",
      17: "U1_IO11", 18: "U1_IO12", 19: "I2S_BCLK", 20: "I2S_LRC", 21: "+5V_U1", 22: "GND",
      23: "GND", 26: "BAT_SENSE", 27: "PPU_DET", 28: "GATE_OE", 30: "SD_MISO", 31: "SD_SCK", 32: "SD_CS",
      39: "SD_MOSI", 40: "BTN_DEBUG", 43: "GND", 44: "GND"}
U2 = {1: "U2_3V3", 2: "U2_3V3", 3: "PPU_EN", 4: "WIRE_SCLK", 5: "WIRE_MOSI", 6: "WIRE_MISO", 7: "WIRE_CS",
      8: "WIRE_READY", 12: "TFT_RST", 15: "TFT_DC", 16: "TFT_CS", 17: "TFT_MOSI", 18: "TFT_SCLK",
      21: "+5V_U2", 22: "GND", 23: "GND", 29: "U2_ID", 43: "GND", 44: "GND"}   # 29 = IO41: role strap via R16 (0 = PPU socket)
for m in (U1, U2):
    for n in range(1, 45):
        m.setdefault(n, NC)

PARTS = [
    ("U1", "EMU16:ESP32-S3-DevKitC-1", "ESP32-S3 (CPU / single chip)", FP_DEVKIT, 63.5, 99.06, U1),
    ("U2", "EMU16:ESP32-S3-DevKitC-1", "ESP32-S3 (PPU)", FP_DEVKIT, 63.5, 205.74, U2),

    # display gate: U1's GPIO 8-12 reach the TFT only while U2 is absent
    ("U3", "EMU16:SN74LVC245A", "SN74LVC245ADWR", "Package_SO:SOIC-20W_7.5x12.8mm_P1.27mm", 167.64, 99.06,
     {1: "+3V3", 2: "U1_IO12", 3: "U1_IO11", 4: "U1_IO10", 5: "U1_IO9", 6: "U1_IO8", 7: "GND", 8: "GND",
      9: "GND", 10: "GND", 11: NC, 12: NC, 13: NC, 14: "GATE_RST", 15: "GATE_DC", 16: "GATE_CS",
      17: "GATE_MOSI", 18: "GATE_SCLK", 19: "GATE_OE", 20: "+3V3"}),
    ("C1", "Device:C", "100n", FP_C, 152.4, 68.58, {1: "+3V3", 2: "GND"}),
    ("R11", "Device:R", "10k", FP_R, 140.97, 130.81, {1: "+3V3", 2: "GATE_OE"}),   # gate off until U1 decides
    ("R15", "Device:R", "470k", FP_R, 132.08, 160.02, {1: "PPU_EN", 2: "GND"}),     # PPU_EN = 0 when U2 is absent
    # U1 reads PPU_EN through R17. Without it an unpowered U1 (pin diode into its dead 3V3 rail) would pull
    # U2's EN line down to ~0.6 V against U2's 10k pull-up; with it EN stays near 3.2 V. Both are 470k so
    # they load that 10k pull-up as little as possible.
    ("R17", "Device:R", "470k", FP_R, 119.38, 160.02, {1: "PPU_EN", 2: "PPU_DET"}),
    ("R16", "Device:R", "1k", FP_R, 132.08, 205.74, {1: "U2_ID", 2: "GND"}),        # role strap, safe if IO41 is driven
]
for i, sig in enumerate(["SCLK", "MOSI", "CS", "DC", "RST"]):
    PARTS.append((f"R{6 + i}", "Device:R", "33", FP_R, 210.82 + 7.62 * i, 99.06,
                  {1: f"GATE_{sig}", 2: f"TFT_{sig}"}))
# Fallback if the gate itself misbehaves: leave U3 out, bridge JP2-JP6 for single-chip and open them for
# two-chip. Never bridge them with U3 fitted (its outputs would be tied to its own inputs).
for i, (pin, sig) in enumerate([("12", "SCLK"), ("11", "MOSI"), ("10", "CS"), ("9", "DC"), ("8", "RST")]):
    PARTS.append((f"JP{2 + i}", "Jumper:SolderJumper_2_Open", "open", FP_SJ, 228.6, 128.27 + 10.16 * i,
                  {1: f"U1_IO{pin}", 2: f"GATE_{sig}"}))
for i, (pin, sig) in enumerate([("12", "SCLK"), ("11", "MOSI"), ("10", "MISO"), ("9", "CS"), ("8", "READY")]):
    PARTS.append((f"R{1 + i}", "Device:R", "33", FP_R, 157.48 + 7.62 * i, 160.02,
                  {1: f"U1_IO{pin}", 2: f"WIRE_{sig}"}))

PARTS += [
    ("J1", "EMU16:TFT_ST7735_1.8in", "TFT 1.8\" ST7735", "Connector_PinSocket_2.54mm:PinSocket_1x08_P2.54mm_Vertical",
     281.94, 99.06, {1: "GND", 2: "+3V3", 3: "TFT_SCLK", 4: "TFT_MOSI", 5: "TFT_RST", 6: "TFT_DC", 7: "TFT_CS",
                     8: "+3V3"}),
    ("J6", "EMU16:MicroSD_Module", "microSD", "Connector_PinSocket_2.54mm:PinSocket_1x06_P2.54mm_Vertical",
     88.9, 48.26, {1: "GND", 2: "+5V_U1", 3: "SD_MISO", 4: "SD_MOSI", 5: "SD_SCK", 6: "SD_CS"}),
    ("J5", "Connector_Generic:Conn_01x04", "Probe", "Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical",
     281.94, 50.8, {1: "TFT_SCLK", 2: "TFT_MOSI", 3: "WIRE_SCLK", 4: "GND"}),

    # audio
    ("J2", "EMU16:MAX98357A_Module", "MAX98357A", "Connector_PinSocket_2.54mm:PinSocket_1x07_P2.54mm_Vertical",
     281.94, 160.02, {1: "I2S_LRC", 2: "I2S_BCLK", 3: "I2S_DIN", 4: NC, 5: NC, 6: "GND", 7: "+3V3_AUD"}),
    ("U4", "Regulator_Linear:LD1117V33", "LD1117V33", "Package_TO_SOT_THT:TO-220-3_Vertical", 340.36, 147.32,
     {1: "GND", 2: "+3V3_AUD", 3: "+5V_U1"}),
    ("C2", "Device:C_Polarized", "10u", FP_CP5, 320.04, 172.72, {1: "+5V_U1", 2: "GND"}),
    ("C3", "Device:C_Polarized", "10u", FP_CP5, 355.6, 172.72, {1: "+3V3_AUD", 2: "GND"}),
    ("C4", "Device:C_Polarized", "470u", FP_CP10, 368.3, 172.72, {1: "+3V3_AUD", 2: "GND"}),
    ("C5", "Device:C", "100n", FP_C, 381.0, 172.72, {1: "+3V3_AUD", 2: "GND"}),

    # power input and per-board diodes
    ("J3", "Connector_Generic:Conn_01x02", "5V in", FP_TERM2, 254.0, 228.6, {1: "5V_IN", 2: "GND"}),
    # power switch: Q1 (P-MOSFET) carries the current; SW9 only pulls its gate to GND (on) or leaves R14
    # holding it at the source (off)
    ("Q1", "Transistor_FET:AO3401A", "SSM3J325F", "Package_TO_SOT_SMD:SC-59", 289.56, 228.6,   # SOT-346 = SC-59
     {1: "PWR_GATE", 2: "5V_IN", 3: "+5V_SYS"}),
    ("R14", "Device:R", "100k", FP_R, 264.16, 228.6, {1: "5V_IN", 2: "PWR_GATE"}),
    ("SW9", "Switch:SW_SPDT", "Power", FP_SLIDE, 254.0, 251.46,
     {1: "GND", 2: "PWR_GATE", 3: NC}),
    ("D1", "Device:D_Schottky", "1N5819", FP_D, 320.04, 218.44, {1: "+5V_U1", 2: "+5V_SYS"}),
    ("D2", "Device:D_Schottky", "1N5819", FP_D, 320.04, 238.76, {1: "+5V_U2", 2: "+5V_SYS"}),
    # Minimum load for the FM5324, not fitted: the module stops 30 s after its load falls under about 80 mA.
    # Fit it only if the board ever goes dark at idle; it then draws 50 mA (0.25 W) whenever SW9 is on.
    ("R18", "Device:R", "100R 1W", FP_R1W, 345.44, 228.6, {1: "+5V_SYS", 2: "GND"}),
    # Optional shunt: fitted, both DevKits share one 5 V rail, so a USB cable in either board powers both and
    # neither is left unpowered next to a running one. Fit it only if both DevKits have a diode between each
    # USB connector and their 5V rail (the YD-ESP32-S3 boards do; their IN-OUT jumper must be bridged so USB
    # power reaches the 5V pin at all).
    ("JP1", "Jumper:Jumper_2_Open", "5V link", "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical",
     345.44, 228.6, {1: "+5V_U1", 2: "+5V_U2"}),

    # battery and level sense
    ("BT1", "Device:Battery_Cell", "18650", "EMU16:BatteryHolder_18650_1x_P72.00mm", 340.36, 68.58, {1: "BAT_RAW", 2: "GND"}),
    # F1 limits a short on the battery wiring. D3 conducts if the cell is inserted backwards: it holds BAT+
    # at about -0.5 V and the fault current trips F1.
    ("F1", "Device:Polyfuse", "FRX300-60F", "EMU16:PTC_Disc_D23.6mm_P10.20mm_LyingFlat", 325.12, 68.58,
     {1: "BAT_RAW", 2: "BAT+"}),
    ("D3", "Device:D_Schottky", "1N5822", "Diode_THT:D_DO-201AD_P12.70mm_Horizontal", 386.08, 99.06,
     {1: "BAT+", 2: "GND"}),
    ("J4", "Connector_Generic:Conn_01x02", "Powerbank battery", FP_TERM2, 368.3, 68.58, {1: "BAT+", 2: "GND"}),
    ("R12", "Device:R", "100k", FP_R, 340.36, 99.06, {1: "BAT+", 2: "BAT_SENSE"}),
    ("R13", "Device:R", "100k", FP_R, 355.6, 116.84, {1: "BAT_SENSE", 2: "GND"}),
    ("C6", "Device:C", "100n", FP_C, 370.84, 116.84, {1: "BAT_SENSE", 2: "GND"}),
    # Bulk capacitor on the powerbank board's battery side: it supplies the current pulses of the boost
    # converter starting into a load, which the cell alone cannot deliver fast enough through the holder,
    # F1 and the wiring (the FM5324 then sees the battery voltage dip, takes it for an overload and stops).
    ("C7", "Device:C_Polarized", "470u", FP_CP10, 391.16, 116.84, {1: "BAT+", 2: "GND"}),
]
BTNS = ["LEFT", "UP", "RIGHT", "DOWN", "A", "B", "X", "Y"]
for i, b in enumerate(BTNS):
    PARTS.append((f"SW{i + 1}", "Switch:SW_Push", b, FP_BTN, 160.02 + 40.64 * (i // 4), 210.82 + 15.24 * (i % 4),
                  {1: f"BTN_{b}", 2: "GND"}))
# Debug button: on U1 (it runs the emulator in both modes); what it does is decided in firmware.
PARTS.append(("SW10", "Switch:SW_Push", "DEBUG", FP_BTN, 160.02, 271.78, {1: "BTN_DEBUG", 2: "GND"}))
# Mode switch: holds U2 in reset (EN low), which U1 reads as "no PPU" and runs single-chip.
PARTS.append(("SW11", "Switch:SW_SPDT", "Mode (single/dual)", FP_SLIDE,
              124.46, 271.78, {1: "GND", 2: "PPU_EN", 3: NC}))
for i in range(4):
    PARTS.append((f"H{i + 1}", "Mechanical:MountingHole", "M3", FP_HOLE, 200.66 + 10.16 * i, 27.94, {}))
# M2 holes under the display module's four corner holes
for i in range(4):
    PARTS.append((f"H{i + 5}", "Mechanical:MountingHole", "M2", FP_HOLE_M2, 200.66 + 10.16 * i, 40.64, {}))
# M2 holes under the SD module's two corner holes at the card-slot end (its socket holds the other end)
for i in range(2):
    PARTS.append((f"H{i + 9}", "Mechanical:MountingHole", "M2", FP_HOLE_M2, 200.66 + 10.16 * i, 53.34, {}))
for i, net in enumerate(["GND", "+3V3", "+5V_U1"]):
    PARTS.append((f"#FLG0{i + 1}", "power:PWR_FLAG", "PWR_FLAG", "", 127.0 + 12.7 * i, 30.48, {1: net}))

NOTES = [
    (20.32, 30.48, "U1: single chip, or CPU + audio + buttons with two chips", 2.0),
    (20.32, 35.56, "microSD: U1 IO39 SCK, IO40 MISO, IO47 MOSI, IO38 CS; the module is supplied from 5 V", 1.27),
    (20.32, 140.97, "U2: PPU with two chips (drives the display). IO41 = GND: role strap", 2.0),
    (167.64, 50.8, "Display gate: /OE (CE) = U1 IO42 (GATE_OE). 10k holds it at 1: gate off.\n"
                   "Single chip: U1 drives GATE_OE to 0 and drives the display. Two chips: it stays 1, U2 drives it.\n"
                   "A->B (DIR) = 1: data flows from U1 to the display. Unused inputs A5-A7 are tied to GND.", 1.27),
    (205.74, 119.38, "Fallback: without U3, bridge JP2-JP6 with solder (single chip only). With U3 fitted they stay open.", 1.27),
    (149.86, 185.42, "U1 <-> U2 SPI link (40 MHz) + READY. 33R series resistors next to the chip that drives each line\n"
                     "(R1, R2, R4: U1; R3, R5: U2).", 1.27),
    (254.0, 30.48, "Display and probe points", 2.0),
    (254.0, 134.62, "Audio: a separate 3.3 V regulator for the amplifier", 2.0),
    (254.0, 203.2, "Power: powerbank (FM5324) 5 V -> Q1 (SW9 drives its gate) -> one diode per board", 2.0),
    (300.0, 248.92, "With JP1 fitted the two boards share 5 V: one USB cable powers both.", 1.27),
    (325.12, 30.48, "Battery: 18650 -> powerbank (FM5324)", 2.0),
    (325.12, 35.56, "BAT_SENSE = BAT+/2 -> U1 GPIO1 (ADC)", 1.27),
    (325.12, 40.64, "F1: short-circuit fuse. D3 conducts if the cell is reversed and trips F1.", 1.27),
    (20.32, 274.32, "Mode: at boot U1 reads PPU_EN (U2's EN line) on IO2 through R17.\n"
                    "1 = two chips, 0 = single chip. SW11 holds U2 in reset; without U2, R15\n"
                    "pulls the line to 0. R17 keeps an unpowered U1 from pulling EN down.", 1.27),
    (149.86, 198.12, "Buttons (U1 internal pull-up, pressed = GND). DEBUG = U1 IO21", 2.0),
]


# ── geometry ─────────────────────────────────────────────────────────────────────────────────────
OUTWARD = {0: (-1, 0), 180: (1, 0), 90: (0, 1), 270: (0, -1)}   # lib pin angle -> outward on the sheet
LABEL = {(-1, 0): (180, "right bottom"), (1, 0): (0, "left bottom"),
         (0, -1): (90, "left bottom"), (0, 1): (270, "right bottom")}


def r(v):
    return round(v, 4)


def label_len(net):
    return 2.54 + 1.1 * len(net) + 1.0


def extents(lib_id, nets):
    """How far a symbol (its graphics plus the stub+label of any vertical pin) reaches above and below
    its origin, in sheet mm, so Reference/Value can sit clear of it."""
    ys = []

    def walk(n):
        if isinstance(n, list):
            if n and n[0] in ("xy", "start", "end", "center") and len(n) >= 3:
                ys.append(float(n[2]))
            for c in n:
                walk(c)
    for u in find_all(LIBSYMS[lib_id], "symbol"):
        walk([c for c in u if not (isinstance(c, list) and c[0] == "pin")])
    top, bottom = max(ys, default=0), -min(ys, default=0)
    for num, (px, py, ang) in pins_of(lib_id).items():
        net = nets.get(int(num), nets.get(num))
        reach = label_len(net) if net else 0
        if ang == 270:
            top = max(top, py + reach)
        elif ang == 90:
            bottom = max(bottom, -py + reach)
        else:
            top, bottom = max(top, py), max(bottom, -py)
    return top + 1.27, bottom


DNP = {"R18"}   # footprint on the board, part not fitted


def build():
    items = []
    seen_refs = set()
    for ref, lib_id, value, fp, x, y, nets in PARTS:
        assert ref not in seen_refs, ref
        seen_refs.add(ref)
        pins = pins_of(lib_id)
        missing = set(pins) - {str(k) for k in nets}
        extra = {str(k) for k in nets} - set(pins)
        assert not missing and not extra, (ref, missing, extra)
        is_flag = ref.startswith("#")
        no_bom = is_flag or lib_id in ("Mechanical:MountingHole", "Jumper:SolderJumper_2_Open")   # nothing to buy
        inst = ["symbol", ["lib_id", Q(lib_id)], ["at", x, y, 0], ["unit", 1], ["exclude_from_sim", "no"],
                ["in_bom", "no" if no_bom else "yes"], ["on_board", "no" if is_flag else "yes"], ["dnp", "yes" if ref in DNP else "no"],
                ["uuid", uid("sym", ref)]]
        if lib_id in ("Device:R", "Device:C", "Device:C_Polarized"):
            ref_at, val_at, just = (r(x + 2.54), r(y - 1.27)), (r(x + 2.54), r(y + 1.27)), "left"
        else:
            top, bottom = extents(lib_id, nets)
            ref_at, val_at, just = (x, r(y - top - 1.27)), (x, r(y + bottom + 2.54)), None
        hide = [["hide", "yes"]] if is_flag else []
        inst.append(["property", Q("Reference"), Q(ref), ["at", *ref_at, 0]] + hide + [effects(justify=just)])
        inst.append(["property", Q("Value"), Q(value), ["at", *val_at, 0]] + hide + [effects(justify=just)])
        inst.append(["property", Q("Footprint"), Q(fp), ["at", x, y, 0], ["hide", "yes"], effects()])
        inst.append(["property", Q("Datasheet"), Q(""), ["at", x, y, 0], ["hide", "yes"], effects()])
        inst.append(["property", Q("Description"), Q(""), ["at", x, y, 0], ["hide", "yes"], effects()])
        for num in sorted(pins, key=lambda s: int(s)):
            inst.append(["pin", Q(num), ["uuid", uid("pin", ref, num)]])
        inst.append(["instances", ["project", Q(PROJECT), ["path", Q("/" + ROOT), ["reference", Q(ref)], ["unit", 1]]]])
        items.append(inst)

        for num, (px, py, ang) in pins.items():
            net = nets.get(int(num), nets.get(num))
            sx, sy = r(x + px), r(y - py)
            if net is None:
                items.append(["no_connect", ["at", sx, sy], ["uuid", uid("nc", ref, num)]])
                continue
            dx, dy = OUTWARD[ang]
            ex, ey = r(sx + dx * STUB), r(sy + dy * STUB)
            items.append(["wire", ["pts", ["xy", sx, sy], ["xy", ex, ey]],
                          ["stroke", ["width", 0], ["type", "default"]], ["uuid", uid("w", ref, num)]])
            la, just = LABEL[(dx, dy)]
            items.append(["label", Q(net), ["at", ex, ey, la], effects(justify=just), ["uuid", uid("l", ref, num)]])

    for i, (x, y, txt, size) in enumerate(NOTES):
        items.append(["text", Q(txt), ["exclude_from_sim", "no"], ["at", x, y, 0],
                      effects(size, "left", bold=size >= 2), ["uuid", uid("note", i)]])
    return items


def lib_symbols():
    return ["lib_symbols"] + [LIBSYMS[k] for k in sorted(LIBSYMS)]


def schematic():
    sch = ["kicad_sch", ["version", 20250610], ["generator", Q("eeschema")], ["generator_version", Q("10.0")],
           ["uuid", ROOT], ["paper", Q("A3")],
           ["title_block", ["title", Q("EMU16 carrier board")], ["date", Q("2026-11-15")], ["rev", Q("0.2")],
            ["comment", 1, Q("Single chip: SW11 on SINGLE or U2 unplugged. Two chips: SW11 on DUAL, U2 running.")],
            ["comment", 2, Q("Draft: module pin orders and the 18650 holder are still to be checked against the parts.")]],
           lib_symbols()]
    sch += build()
    sch += [["sheet_instances", ["path", Q("/"), ["page", Q("1")]]], ["embedded_fonts", "no"]]
    return sch


def main():
    os.makedirs(OUT, exist_ok=True)
    with open(os.path.join(OUT, f"{PROJECT}.kicad_sch"), "w", encoding="utf-8", newline="\n") as f:
        f.write(dump(schematic()) + "\n")
    lib = ["kicad_symbol_lib", ["version", 20250610], ["generator", Q("kicad_symbol_editor")],
           ["generator_version", Q("10.0")]]
    for k, v in CUSTOM.items():
        lib.append(v)
    with open(os.path.join(OUT, "emu16.kicad_sym"), "w", encoding="utf-8", newline="\n") as f:
        f.write(dump(lib) + "\n")
    with open(os.path.join(OUT, "sym-lib-table"), "w", encoding="utf-8", newline="\n") as f:
        f.write('(sym_lib_table\n\t(version 7)\n\t(lib (name "EMU16")(type "KiCad")(uri "${KIPRJMOD}/emu16.kicad_sym")(options "")(descr "EMU16 custom symbols"))\n)\n')
    pro = os.path.join(OUT, f"{PROJECT}.kicad_pro")
    if not os.path.exists(pro):
        with open(pro, "w", encoding="utf-8", newline="\n") as f:
            f.write('{\n  "meta": {\n    "filename": "emu16.kicad_pro",\n    "version": 3\n  }\n}\n')
    print("wrote", os.path.normpath(OUT))


if __name__ == "__main__":
    main()
