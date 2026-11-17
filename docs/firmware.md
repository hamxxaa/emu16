# Firmware (ESP32-S3)

A PlatformIO/Arduino project under `firmware/` (open *that* folder in PlatformIO, not the repo
root) that boots the shared emulator core on the real handheld. See
[Architecture](architecture.md#firmware) for how it relates to the other two hosts.

## No second emulator copy

`firmware/src/emu_shim.cpp`, `firmware/src/ppu_shim.cpp`, and `firmware/src/apu_shim.cpp` `#include`
the real `emulator/emu.cpp`/`ppu.cpp`/`apu.cpp` directly — there is no forked or hand-ported copy of
the CPU/PPU/APU for Arduino. If you ever need to touch core emulation behavior, you're editing the
one shared file, and firmware picks it up automatically on next build.

**Audio is live.** A ROM's `sys_apu_submit`/`music_frame()` output real sound: a MAX98357A I2S amp +
speaker, driven by a dedicated audio task on core 0 while the game runs on core 1 (see
[Audio](#audio)). **Two-chip builds** (below) additionally run the display on a *second* ESP32-S3
over an SPI link.

## Hardware

Pins (`firmware/src/hw_pins.h`; the TFT's own pins are TFT_eSPI build flags in
[`firmware/platformio.ini`](../firmware/platformio.ini), not `hw_pins.h`):

| Function | Pins |
|---|---|
| D-pad | LEFT 4 · UP 5 · RIGHT 6 · DOWN 7 |
| Buttons | A 15 · B 16 · X 17 · Y 18 |
| I2S audio → MAX98357A amp | BCLK 13 · LRC 14 · DIN 3 |
| TFT (via `platformio.ini`) | SCLK 12 · MOSI 11 · CS 10 · DC 9 · RST 8 |
| SD card (pins reserved, not used yet) | SCK 39 · MISO 40 · MOSI 47 · CS 38 |
| Inter-chip SPI, CPU chip (master) | SCLK 12 · MOSI 11 · MISO 10 · CS 9 · READY 8 (in) |
| Inter-chip SPI, PPU chip (slave) | SCLK 4 · MOSI 5 · MISO 6 · CS 7 · READY 15 (out) |
| Carrier board (`auto` only) | role strap 41 · PPU_DET 2 · GATE_OE 42 |
| Carrier board (reserved, not read yet) | DEBUG button 21 · battery sense 1 (ADC) |

All 8 button pins are `INPUT_PULLUP` (active-low: pressed reads `LOW`). Display is driven via
`TFT_eSPI` over SPI (`tft.init()`, rotation 3, byte-swap enabled for RGB565). ⚠️ Both boards are
**ESP32-S3-N16R8** = octal PSRAM, which reserves **GPIO 35-37**; the SD pins above avoid them.
I2S DIN is on strapping pin 3, which is safe because the amp's DIN is an input. On a two-chip
`cpu` build the TFT is gone and its freed pins (8-12) become the inter-chip SPI master. The PPU chip
keeps the TFT on 8-12 and takes the slave link on 4-7 and 15.

## Boot flow (`setup()`)

This is the single-chip path; the CPU and PPU roles branch to their own setup (the wire link, and for
the PPU role the receive loop) — see [Two chips](#one-or-two-chips-the-build-configs).

1. `Serial.begin(115200)`, 3 s delay (lets a serial monitor attach before the first log line).
   The `auto` build then reads its role from the carrier board (`board_detect()`, see
   [Choosing the role at boot](#choosing-the-role-at-boot-auto)).
   If a self-test is selected (`DIAG` in `selftest.h`, see [Self-tests](#self-tests-selftesth)), it
   runs instead of everything below.
2. Configure button pins.
3. Init audio I2S (before the display, so I2S claims its DMA channel cleanly).
4. Init the TFT.
5. `initialize_cpu()` — resets CPU/PPU/APU state. The **font is not host-loaded** — it ships inside every
   ROM (`io.lib`'s `font8x8` array, part of DATA), so there's no load-order dependency between "font
   present" and "ROM present." The host seeds no default palette either, so a ROM that boots standalone
   must upload its own, same as `examples/menu.txt` does.
6. `build_rom_list()` — mount LittleFS, enumerate `*.rom` files at the root.
7. `emu_set_syscall_handler(handle_syscall)`.
8. `load_rom_from_flash("/menu.rom")` — the firmware always boots the menu; games are reached by the
   menu calling `sys_load_rom`.
9. Start the **audio task** last, so all APU state written on this core (the reset above) is in place
   before the other core begins reading it — no boot-time race.

## Main loop (`loop()`)

Per iteration: read buttons into the guest `INPUT` byte → `run_frame_instructions()` (one budgeted
batch of CPU execution) → if a `sys_load_rom`/`sys_reset` syscall set a pending ROM, swap it in
(reset CPU, reload, `have_prev_frame = false` so the new ROM's first frame always pushes) → otherwise
display.

**The display is the PPU path** — every ROM drives the PPU: convert the PPU's composed indexed
framebuffer to RGB565, then **only push to the TFT if the converted pixels differ from the last pushed
frame** (`memcmp` against `prev_frame_buffer`). Games call `sys_present()`/`ppu_present()` every loop regardless of whether
anything changed, so "did the PPU produce a new frame" is always true — the real dirty signal is
whether the *pixels* changed. A `pushImage` SPI transfer is the expensive part (~8 ms), so skipping
it on a static frame (a paused menu, an idle dialog) is a real win; an animating/scrolling game still
pushes every frame, same as it always would. Rolling average timings (emulate / convert+compare+push)
print to `Serial` every 60 frames when `ENABLE_DEBUG_LOGS` is on.

Frame pacing: after the emulate+display work, `loop()` sleeps out the remainder of
`g_frame_target_ms` (set by `sys_set_fps`, default 16 ms ≈ 60 Hz) if the frame finished early.

(In the CPU role there is no local display step — the frame's command stream was already sent over
the wire during `run_frame_instructions`, and the *other* chip composed and pushed it in parallel. See
[Two chips](#one-or-two-chips-the-build-configs).)

## Syscall handler

`handle_syscall()` in `main.cpp` implements every syscall in [syscalls.md](syscalls.md#reference)
against real flash storage:

- **ROM list/load (1-4)** — enumerated once at boot (`g_rom_list`); `sys_load_rom`/`sys_reset` halt
  the CPU and set `g_pending_rom`, actually swapped in at the top of the next `loop()` (not
  mid-syscall — the CPU has to fully unwind first).
- **Save/asset syscalls (7-11)** — namespaced by `g_current_rom` (the currently loaded ROM's
  basename, set on every load), via [`storage.h`](#storage)'s `write_file`/`read_file`/`open_ro`.
  The asset pack's TOC (`g_toc`, up to 64 entries) is parsed once per ROM load
  (`load_asset_toc()`) from `/<rom>.pak`; the blob bytes themselves stay on flash and are streamed
  on demand (`f.seek(offset)` + a 512-byte-chunked read loop for `sys_ppu_dma`, a direct
  bounded read for `sys_asset_load`).
- **`sys_set_fps` (12)** sets `g_frame_target_ms` directly, affecting the sleep at the end of every
  `loop()` iteration from the next frame on.
- **PPU syscalls (13-15)** go through a small `ppu_sink` seam: in the single-chip role they're thin
  passthroughs to `ppu_receive`/`ppu_write` (see [Architecture → PPU](architecture.md#ppu)); in the
  CPU role they become SPI sends to the PPU chip (see [Two chips](#one-or-two-chips-the-build-configs)).
  Either way `sys_ppu_submit` calls `emu_request_present()` on a `PRESENT`-terminated stream, which is
  what lets the CPU core track frame-yield state consistently across all hosts and both configs.
- **APU syscalls (16-17)** — `sys_apu_submit` hands the command bytes to the audio task (never touches
  the synth on this core); `sys_apu_ticks` returns the APU's free-running 60 Hz counter. See
  [Audio](#audio).

## Audio

A ROM's APU output reaches a MAX98357A I2S amp + speaker, with the synth deliberately **decoupled from
the game loop** (the same "two clocks" idea the [APU](architecture.md#apu) is built on):

- A dedicated **audio task on core 0** loops `apu_render()` → `i2s_write()` forever. `i2s_write` blocks
  until the DMA drains, so the task **self-clocks at the APU's sample rate** — no timer. The game loop
  runs on core 1, unaffected.
- `sys_apu_submit` (on core 1) does **not** call the synth. It hands the raw command bytes across to
  the audio task through a FreeRTOS **MessageBuffer** (atomic sends — a batch that doesn't fit is
  dropped whole, never truncated). The task drains it and calls `apu_receive` itself, so the APU's
  voice state is touched by exactly one core: the cross-core race can't exist, no lock needed.
- This is the legacy `driver/i2s.h` API (the pinned Arduino-ESP32 2.0.17 / ESP-IDF 4.4 toolchain ships
  only that; the newer `i2s_std.h` doesn't exist there — see the platform pin in `platformio.ini`).
- Power note: feed the amp its own supply if you can. Sharing the ESP32's 3.3 V rail works but audio
  current spikes can sag it (a real source of intermittent distortion, separate from any code).

## One or two chips (the build configs)

The firmware builds four ways from one tree, selected by a `platformio.ini` env (a `-D WIRE_ROLE_*`
define). Same board (`esp32-s3-devkitc-1`) for all four. A chip plays one of three roles (`board.h`):
the `single`, `cpu` and `ppu` envs fix it at build time, `auto` reads it from the carrier board at boot.

| Env | Runs | Role |
|---|---|---|
| `single` (default) | CPU + PPU + APU, all local | today's one-board handheld |
| `cpu` | `emu.cpp` + `apu.cpp`, inputs, storage, SPI **master** | the game+audio chip of a pair |
| `ppu` | `ppu.cpp` + the TFT, SPI **slave** | the display chip of a pair |
| `auto` | any of the three, chosen at boot | one image for both carrier-board sockets |

```bash
pio run -e cpu -t upload     # (make flash-cpu) — flash the game chip
pio run -e ppu -t upload     # (make flash-ppu) — flash the display chip
```

A `ppu_sink` seam inside the handler picks where the PPU syscalls go — the local PPU in the
single-chip role, the SPI link in the CPU role. The shared core and every game are byte-for-byte
identical across all of them; only that seam differs. (pc_emu and the browser run everything in one process, so
the split is a firmware-only concept.)

**The wire** (5 signals + common ground): SPI **SCLK/MOSI/MISO/CS** (CPU chip = master) plus a
**READY** line the PPU chip drives — high when it's armed to receive, low while it composes+pushes. The
master waits on READY before each send, which is both flow control and frame pacing. The master's READY
input is pulled down, so a missing PPU reads as "stuck low" and is reported on serial. Framed messages
are `[type][len][flags]` + payload padded to a 4-byte multiple (ESP32 SPI-DMA wants word-aligned
transfers); `sys_ppu_dma` and `sys_ppu_upload` merge into one "write these bytes to PPU RAM" message,
since on the CPU chip both just read a source and ship it.

**The two chips run in parallel.** `wire_send` returns once the bytes are transferred — it does *not*
wait for the PPU's compose+push. So the `cpu` board runs the next frame's logic while the `ppu` board
composes and pushes the current one. Frame time is `max(game logic, compose+push)`, not their sum. The
only step that isn't overlapped is the SPI transfer itself (`spi_device_transmit` blocks the sender);
the link runs at 40 MHz to keep it small. The inter-chip pins route through the GPIO matrix, so 40 MHz
depends on short, solid wiring; if the `WireLoopback` diagnostic reports mismatches, lower
`WIRE_CLOCK_HZ` in `wire.cpp` to 26.67 MHz or 20 MHz (10 MHz is the safe fallback) and reflash only
the `cpu` board. A 2 KB command buffer takes ~0.4 ms at 40 MHz and ~1.6 ms at 10 MHz.
A live `== FPS n | emulate x us/frame ==` line prints to the
`cpu` board's serial. Frame pacing (`g_frame_target_ms`, default 16 ms ≈ 60 fps, set by `sys_set_fps`)
stays on the `cpu` board; the `ppu` board has no say in timing.

### Choosing the role at boot (`auto`)

The carrier board has two DevKit sockets: U1 (buttons, audio, storage) and U2 (display). Both get the
same `auto` image, and `board_detect()` picks the role before any display or wire code runs:

| Socket | Role strap (IO41) | PPU_DET (IO2) | Role | Drives the display |
|---|---|---|---|---|
| U2 | 0 (1k to GND) | not read | PPU | U2 |
| U1 | 1 (open, internal pull-up) | 1 | CPU (two chips) | U2 |
| U1 | 1 | 0 (mode switch on "single", or U2 absent) | single | U1, through the display gate |

- **The display gate.** U1's TFT pins (8-12) reach the display through a 74LVC245 whose /OE is GATE_OE
  (IO42, 10k pull-up: off by default). Only the single-chip role drives it low. If U1 opened the gate
  while U2 also drove the display, the five lines would fight through 33R, so every uncertain case
  leaves it off: an unsettled PPU_DET reading (sampled in rounds of 16) boots the CPU role with the
  gate off, and at worst the screen stays dark.
- **PPU_DET is read as a plain input.** It is U2's EN line behind 470k; an internal pull (~45k) would
  form a divider with it and read the wrong level.
- **READY is waited on without a timeout.** In the CPU role `wire_send` never sends blind: every
  `WIRE_TIMEOUT_MS` it prints `wire: waiting for READY` and keeps waiting. (The fixed `cpu` env keeps
  its "send anyway after 1 s" behaviour.)
- **Restart on a change.** If PPU_DET differs from its boot value for 100 ms (the mode switch moved,
  U2 was powered off or on), U1 closes the gate and restarts. If READY stays low for more than 1 s after
  the link has carried a message, the PPU chip has restarted and its RAM is empty: once READY returns,
  U1 restarts too, so everything is sent again.
- **It needs the carrier board.** On a bare DevKit IO2 floats and the result is undefined; use the
  fixed envs there.

```bash
make flash-auto UPLOAD_PORT=COMx    # the same image on each socket, one board at a time
make uploadfs UPLOAD_PORT=COMx      # the ROMs go to the U1 board
```

## Storage

[`firmware/src/storage.h`](../firmware/src/storage.h) wraps save and asset-pack I/O with a
`STORAGE_FS` macro (currently `LittleFS`) and five helpers (`write_file`, `read_file`,
`exists`, `open_ro`, `ensure_dir`). ROM enumeration and filesystem mounting still use
`LittleFS` directly in `main.cpp`. Full SD integration will need to change those paths
as well as initialize the SD bus.

## Toggles (`main.cpp`)

Compile-time `constexpr bool`s at the top of `main.cpp`:

- `ENABLE_DEBUG_LOGS` (`true`) — serial output: ROM load messages, `build_rom_list` count, the live
  FPS/timing line.
- `ENABLE_AUDIO` (`true`) — the whole I2S audio path + task; `false` builds the firmware without audio.

## Self-tests (`selftest.h`)

`constexpr Diag DIAG` in `firmware/src/selftest.h` selects one on-device self-test, which replaces the
firmware and exercises one piece of hardware in isolation, so a wiring fault reads differently from a
software one. `Diag::None` (the default) runs the firmware normally.

| `DIAG` | What it does | Role |
|---|---|---|
| `Framebuffer` | fills the TFT solid green | single |
| `AudioTone` | a raw 440 Hz I2S tone, APU bypassed (proves the amp/speaker) | single, cpu |
| `ApuBlip` | the real APU plays a repeating blip (proves the synth path) | single, cpu |
| `WireLoopback` | byte-perfect check of the inter-chip SPI; prints sent/matched/mismatched counts | cpu and ppu (flash both) |
| `TestPattern` | sends a bouncing sprite over the wire | cpu |
| `TftBars` | color-bar test on the display chip, before any command crosses the wire | ppu |

## Build & flash

```bash
make flash       # single-chip build -> upload (pio run -t upload, default env = single)
make stage       # rebuild every shipped game and copy its .rom (+ .pak) into firmware/data/
make uploadfs    # push firmware/data/*.rom (+ .pak) to LittleFS
make monitor     # serial monitor @115200

# two-chip roles (connect one board at a time, or pass UPLOAD_PORT=COMx):
make flash-cpu   make flash-ppu       # flash the game chip / the display chip
make mon-cpu     make mon-ppu

# carrier board: one image for both sockets (pass UPLOAD_PORT=COMx / MON_PORT=COMx):
make flash-auto  make mon-auto
```

`firmware/data/` holds the games the handheld ships with. `python tools/build_game.py --stage <game>`
builds one game and copies its `.rom` and `.pak` there (a ROM built any other way can be dropped in
by hand). After `make uploadfs` it appears in the menu's ROM list
on next boot (or immediately, since `build_rom_list()` re-mounts and re-scans LittleFS on the
firmware's own boot, not just at flash time). For a two-chip setup the ROMs + `.pak`s live on the
**`cpu`** board (it owns storage); the `ppu` board holds no game data.

### Measurement builds

Each config has a measurement twin (`single_prof`, `cpu_prof`, `ppu_prof`, `auto_prof`; `PROFILE=1`
on the `flash`/`uploadfs`/`flash-cpu`/`flash-ppu`/`flash-auto` targets). It is the same firmware compiled with
`EMU_PROFILE`, which times every phase of a frame ([`src/profile.h`](../firmware/src/profile.h)):
VM, syscalls by kind, compose, convert, the changed-frame check, push and idle on the emulator
boards; READY wait and SPI transfer on the `cpu` board; message wait, command execution, compose,
convert and push on the `ppu` board. Every 250 ms every board prints a
`PROF n=... frame=avg/max vm=avg/max ...` line with each phase's per-frame mean and worst frame.
Without `EMU_PROFILE` the timers compile away. The benchmark ([`bench/README.md`](../bench/README.md))
parses these lines into per-step phase tables.
