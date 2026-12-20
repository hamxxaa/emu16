# Building the board

How the carrier board's files are made, how to check them, and how to build the circuit on
breadboards and bring it up. What the circuit does and why is in [carrier-board.md](carrier-board.md).

## Files

Everything is under `hardware/`.

- `tools/gen_schematic.py`: the source of truth for the circuit. Every pin of every part is listed with
  its net, or `NC` for a pin left open on purpose. It writes `emu16/emu16.kicad_sch`.
- `emu16/emu16.kicad_sch`, `emu16/emu16.pdf`: the schematic and its plot. Generated; do not edit the
  schematic by hand.
- `emu16/emu16.kicad_sym`: project symbols (DevKit, TFT module, amplifier module, SD module, the 245 as
  used here).
- `tools/check_netlist.py`: compares KiCad's exported netlist with the connections in
  `gen_schematic.py`.
- `tools/gen_pcb.py`: writes `emu16/emu16.kicad_pcb` from the exported netlist, so parts, footprints and
  nets always match the schematic. Placement is the `PLACE` table in that script. The board is now
  routed, so `emu16.kicad_pcb` is a source file: `gen_pcb.py` refuses to write over a board that has
  tracks. Changes to the board are made in KiCad from here on.
- `emu16/emu16.pretty/`: project footprints drawn from caliper measurements of the parts (the DevKit on
  two 1x22 sockets, the 18650 holder, the 5 mm-pitch electrolytic, the polyfuse lying flat, the
  KLS7-SS06 slide switch, the 5.0 mm screw terminal). `gen_pcb.py` writes them.
- `tools/gen_breadboard.py`: writes `breadboard/emu16_breadboard.html`, the same circuit on two
  breadboards (below).
- `bringup/board_test/`: a test program for U1 on the breadboard build or the board.
- `emu16/fab/`: the fabrication files of each ordered revision (`emu16-revA-gerber.zip`: Gerbers and
  drill files). The revision is printed on the back silkscreen and tagged in git (`hw-revA`).

## Regenerate and check

```bash
KICAD_CLI="$LOCALAPPDATA/Programs/KiCad/10.0/bin/kicad-cli.exe"
python hardware/tools/gen_schematic.py
"$KICAD_CLI" sch erc --severity-all -o hardware/emu16/erc.rpt hardware/emu16/emu16.kicad_sch
"$KICAD_CLI" sch export netlist --format kicadsexpr -o hardware/emu16/emu16.net hardware/emu16/emu16.kicad_sch
python hardware/tools/check_netlist.py
"$KICAD_CLI" sch export pdf -o hardware/emu16/emu16.pdf hardware/emu16/emu16.kicad_sch
```

ERC must report 0 violations and `check_netlist.py` must print `OK`. The project footprints in
`emu16.pretty/` were written by `gen_pcb.py`; with the board routed, edit them in KiCad.
`gen_schematic.py` finds KiCad's symbol libraries in the default install folder; pass another folder as
its argument or set `KICAD_SHARE`.

Then the board check and the breadboard page:

```bash
"$KICAD_CLI" pcb drc --schematic-parity --severity-all -o hardware/emu16/drc.rpt hardware/emu16/emu16.kicad_pcb
python hardware/tools/gen_breadboard.py
```

DRC must report 0 errors, 0 unconnected items and 0 schematic parity issues; the silkscreen warnings
are cosmetic. If the schematic changes, update the board from it in KiCad (Tools > Update PCB from
Schematic) and route the new connections there.

Before ordering, print the board at 1:1 and press both DevKits and every module through the paper: it
shows the row spacing (25.05 mm, measured), the module outlines and which end of each header is pin 1.

## Fabrication files

The board is made unassembled, as a two-layer, 1.6 mm board; every part is soldered by hand. The
Gerber and drill files for the fab come from the routed board:

```bash
mkdir -p gerber
"$KICAD_CLI" pcb export gerbers --layers F.Cu,B.Cu,F.Paste,B.Paste,F.Silkscreen,B.Silkscreen,F.Mask,B.Mask,Edge.Cuts \
    --no-x2 --subtract-soldermask -o gerber hardware/emu16/emu16.kicad_pcb
"$KICAD_CLI" pcb export drill --format excellon --excellon-units mm --excellon-separate-th \
    --excellon-oval-format alternate -o gerber/ hardware/emu16/emu16.kicad_pcb
```

The zip of that folder is what goes to the fab. Smallest track 0.25 mm, clearance 0.2 mm, smallest hole
0.3 mm: within the standard class of the common fabs. A board change after an order is a new revision:
new silkscreen text, new zip in `emu16/fab/`, new tag.

## The breadboard build

`breadboard/emu16_breadboard.html` is an interactive page: hover over a part or a wire to see its net
and the parts it connects, follow the wire list step by step and tick each wire off. `gen_breadboard.py`
models every strip, rail, leg and wire and refuses to write the page unless the result matches
`emu16.net` net for net. The page explains how each section of the circuit works
(`tools/breadboard_howto.html`).

Differences from the PCB: the screw terminals become direct wires; D3, the probe header J5 and the
solder jumpers JP2-JP6 are left out; C7 is soldered across the FM5324 module's B+ and B- pads, since in
a breadboard strip it would sit behind the same contacts that cause the voltage dips.

## Bring-up

Flash `bringup/board_test` on U1 (`pio run -t upload -t monitor` from that folder) and type one letter
in the serial monitor:

| Key | Test | Expected |
|---|---|---|
| `t` | tone on the amplifier | two notes, the second one higher |
| `s` | microSD card | card type, size and the files on it |
| `b` | buttons, for 20 s | each button prints pressed, then released |
| `d` | display through the gate (SW11 on single) | red, green, blue, white, then "EMU16" on black |
| `m` | mode and role lines | IO2 = 1 with U2 running, 0 otherwise; IO41 = 1 in U1's socket |
| `v` | battery sense | the cell voltage (IO1 reads half of it) |

The breadboard page's wire list says after which step to run which test.

For the games, flash the `auto` firmware on both boards (`make flash-auto UPLOAD_PORT=COMx`, see
[docs/firmware.md](../firmware.md)). Put SW11 on "dual" to flash U2: on "single" it is held in reset
and the upload tool cannot reach it.

## Fitting the modules

- **TFT:** it lies to the left of J1 with its screen facing out, so J1 pin 1 (GND) is the top pin.
- **Amplifier:** it lies to the left of J2, components up, so J2 pin 1 (LRC) is the lower pin.
- **SD module:** on a straight header, flat on the back on J6, with its card slot at the right edge.
- **Speaker:** 8 Ω, on the amplifier's screw terminal. From 3.3 V the amplifier gives at most about
  0.7 W, so a 1.5 W speaker is safe.
