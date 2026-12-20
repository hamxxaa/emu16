# Carrier board

The handheld is a carrier board that two ESP32-S3-DevKitC-1 boards plug into, with a 1.8" ST7735 TFT,
a MAX98357A amplifier and speaker, a microSD module, nine buttons and an 18650 cell behind an FM5324
powerbank module. The same board runs one chip or two, chosen at boot. This page describes the circuit
and the reasons behind it; [building.md](building.md) covers the files, the generators and the
breadboard build. The breadboard page's "How it works" section follows every signal in more detail.

## One chip or two

| PPU_EN at U1's boot | Mode | U2 | Display driven by |
|---|---|---|---|
| 1 | Two chips | running | U2 |
| 0 (SW11 on "single", or U2 unplugged) | Single chip | held in reset, or absent | U1 |

- **The shared pins.** U1's GPIO 8-12 drive the TFT in single-chip mode and carry the 40 MHz SPI link
  to U2 in two-chip mode. In two-chip mode U2 drives the TFT, so if U1's pins reached the TFT directly
  the two boards would drive the same lines against each other.
- **Display gate (U3).** U1's pins reach the TFT through an SN74LVC245A with DIR fixed A->B. Its /OE is
  GATE_OE, driven by U1's IO42; R11 (10k) pulls it high, so the gate stays off until U1 has chosen
  single-chip mode and drives it low. With /OE high the outputs are high-impedance and U2 owns the lines.
- **Mode switch (SW11).** PPU_EN is U2's EN (reset) line. U2's own pull-up holds it high; SW11 pulls it
  to GND; R15 (470k) holds it low when U2 is not plugged in. U1 reads it on IO2 through R17 (470k).
- **Why U2 is held in reset instead of switched off.** An ESP32 without supply is half-fed through the
  protection diodes on its pins by the other board's signals, and its behaviour is undefined. In reset
  it stays powered and all its pins are high-impedance.
- **Why R17 is 470k.** When U1 is unpowered, the protection diode on its IO2 pin pulls PPU_EN towards
  U1's dead 3.3 V rail. Connected directly, EN falls to about 0.6 V and U2 cannot leave reset; through
  470k it stays near 3.2 V, so U2 can run and be flashed on its own. R15 and R17 are large because both
  load U2's 10k pull-up.
- **Role strap.** U2's IO41 goes to GND through R16 (1k); on U1 it is open. One firmware image reads it
  at boot to know which socket it is in. R16 keeps a pin driven high by mistake from shorting.
- **Gate bypass (JP2-JP6).** Five solder jumpers, open by default, each from a U3 input to the matching
  output: a fallback for a board built without U3 (bridged = single chip, open = two chips). Never
  bridge them with U3 fitted.

The firmware's `auto` environment uses these lines: the same image goes on both sockets, takes its role
from the role strap and, on U1, from PPU_EN, drives GATE_OE low only in single-chip mode, and restarts
when PPU_EN changes ([docs/firmware.md](../firmware.md), "Choosing the role at boot"). The fixed
`single`, `cpu` and `ppu` environments ignore these lines, so a fixed `single` build never opens the
gate and the TFT stays dark on this board.

## Inter-chip link

U1 is the SPI master, U2 the slave: SCLK, MOSI and CS from U1, MISO and READY from U2. READY is flow
control; U2 holds it high while it can take a message. It is pulled to GND on U1's side, so an absent
U2 or one in reset reads as "not ready".

R1-R5 (33 Ω) damp ringing at 40 MHz. A series resistor works best next to the pin that drives the line,
so R1 (SCLK), R2 (MOSI) and R4 (CS) sit between U1's header rows and R3 (MISO) and R5 (READY) beside
U2's pins. Each link line is then as long as the straight path between its two pins (44-70 mm).

The link runs at 40 MHz on the breadboard build too, with a second ground wire laid next to the SPI
wires. If a longer wiring shows errors, the clock in `firmware/src/wire.cpp` can go down to 26.67 or
20 MHz.

## Power

```
18650 -> F1 -> FM5324 (charger, boost to 5 V) -> 5V_IN -> Q1 (SW9) -> +5V_SYS -> D1 -> U1 5V
                                                                               -> D2 -> U2 5V
U1 5V -> U4 (LD1117, 3.3 V) -> amplifier
```

- **Q1 carries the current, SW9 only switches it.** Small slide switches are rated for about 500 mA and
  the board can approach 1 A in peaks. SW9 pulls the gate of Q1 (SSM3J325F, P-channel) to GND; R14
  (100k) holds it at the source otherwise. With 5 V on the gate Q1 conducts at about 150 mΩ.
- **Starting the FM5324 without its button.** The module starts its output when it sees a load appear
  and goes to standby 30 s after the load falls under about 80 mA. Its K button is not wired: switching
  SW9 on connects the load and the module starts, switching it off removes the load and the module
  stops. It does not start the boost below 3.21 V and stops at 2.90 V. B- and 5V- are the same node
  (the chip has one ground), so the cell's negative end is the board's GND.
- **R18, a minimum load, not fitted.** If the board ever draws under the module's 80 mA long enough for
  it to go to standby, fit a 100 Ω 1 W resistor in R18 (top left on the front). It sits after Q1, so it
  draws 50 mA (0.25 W) only while SW9 is on, and the module still stops when the board is switched off.
  The cost is that 50 mA of battery life and a little heat; the breadboard build has not needed it.
- **C7 (470 µF) on BAT+.** When the FM5324 starts into a load it draws pulses of several amps from the
  cell. Through the holder contacts, F1 and any wiring, BAT+ dips with each pulse; if the output then
  stays under 4.62 V for 14 ms the chip takes it for an overload, stops, and tries again: the level LEDs
  blink and no 5 V comes out. On the breadboard the dips went from a 4.0 V cell down to 2.8 V. C7 next
  to the module's battery input supplies the pulses; with it the module starts every time.
- **Battery protection.** F1 (Fuzetec FRX300-60F: 3 A hold, 6 A trip) is in series with the cell: an
  unprotected 18650 can deliver more than 20 A into a short. D3 (1N5822) sits reversed across BAT+ and
  GND after the fuse: a cell inserted backwards makes it conduct, which holds BAT+ near -0.5 V and trips
  F1, so the FM5324 never sees -4 V.
- **One diode per DevKit (D1, D2).** A USB cable in one board cannot feed the battery side or the other
  board. The flip side: with the battery off and USB in only one board, the other one is unpowered and
  half-fed through the signal lines. Power both (battery, or two USB cables), or fit **JP1**, which
  joins the two 5V pins so one cable powers both.
- **The DevKit's IN-OUT jumper.** On the YD-ESP32-S3 boards used here, each USB connector reaches the
  board's 5 V rail through its own diode, and the 5V pin reaches it through a third diode that the
  IN-OUT solder jumper bypasses. With IN-OUT open, USB power never comes out on the 5V pin, and the SD
  module and the amplifier (fed from U1's 5V pin) stay dark when running from USB. Bridge IN-OUT on
  both boards; the USB diodes then keep two cables, or a cable and the battery, from feeding each
  other, which also makes JP1 safe. Leave the USB-OTG jumper open.
- **A separate 3.3 V for the amplifier (U4).** Loud audio draws current peaks that would pull the
  ESP32's own 3.3 V down, so the amplifier gets its own LD1117 from U1's 5V pin. With about 4.6 V at
  its input it has almost no headroom; when the input sags, its output falls below 3.3 V, and the
  amplifier (which works down to 2.5 V) only loses some peak power.
- **Battery level.** BAT+ / 2 (R12, R13, C6) on U1 IO1. With SW9 off the divider, the FM5324 in
  standby and the leakage of D3 and C7 draw an estimated 0.1 mA from the cell (not measured).

The DEBUG button (IO21) and the battery sense (IO1) are wired but not read by the firmware yet.

## Board layout

150 x 95 mm, two layers, an M3 mounting hole 4.5 mm in from each corner.

- **Front:** the TFT in the middle, the D-pad on the left, A/B/X/Y on the right, the DEBUG button top
  right, the power and mode switches top left, F1 lying flat over the battery area.
- **Back:** both DevKits on sockets with their USB ends toward the top edge (5.35 mm in from it), the
  SD module lying flat, the 18650 holder along the bottom edge, the screw terminals at the left edge.
- **Heights.** The DevKits sit 11.1 mm up (8.5 mm socket + 2.6 mm header plastic), the battery holder is
  21 mm tall and the screw terminals 19 mm; the SD module lies flat 11 mm up. On the front the TFT is
  11 mm up and 4.4 mm thick, and the amplifier's speaker terminal makes it the tallest front part.
- **Under the TFT.** The DevKits' courtyards cover only the two socket strips, so low front parts (U3,
  its jumpers, resistors) sit between each DevKit's header rows, under the TFT module.
- **TFT:** landscape with its pins on the right, as the games are played. M2 holes H5-H8 under its
  corner holes take 11 mm standoffs.
- **Amplifier:** at the right edge, components up, speaker terminal on the far side. Its regulator and
  electrolytics stand in a column beside where the module lies, so nothing tall is under it.
- **SD module:** with a straight header, flat on the back, card slot at the right edge; M2 holes H9 and
  H10 under the two corner holes at the slot end.
- **F1** would stand about 30 mm tall, so its legs are bent over and it lies flat on the front.
- **Slide switches** (KLS7-SS06) stand with their levers up from the front; their holes also take
  three wires to a switch mounted in a case.
- **Antenna keep-outs:** a rule area under each DevKit's antenna end, out to the tip of the ESP32
  module (7 mm past the DevKit board), forbids tracks, vias and copper fill on both layers; copper there
  shortens the wireless range. U1's has a notch for F1's BAT+ lead, which lies under the antenna tip; the
  firmware does not use the radio.
- **Net classes:** signals 0.25 mm, the 5 V and 3.3 V nets 0.8 mm, the battery path (BAT_RAW, BAT+)
  1.5 mm, 0.2 mm clearance everywhere, vias 0.6/0.3 mm. These are within what common fabs make at their
  standard price.
- **Copper:** two layers, GND poured on both, joined by stitching vias about every 6 mm and around the
  small pour islands. Signals and supplies are routed in tracks; GND is carried by the pours.
- **Module outlines** for the TFT (with its visible area), the amplifier and the SD module are drawn on
  `Dwgs.User` from measured sizes, to judge placement by eye; DRC does not use them.
