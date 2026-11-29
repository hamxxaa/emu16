# Architecture

EMU16 is one system built in four layers: **hardware** you can hold, **firmware** that runs on it,
a **shared emulator core** that also runs without the hardware, and **software** (compiler and tools)
that targets it from a development machine. This page shows how the layers fit together. For the
short version see the [README](../README.md).

## The four layers

```
┌─────────────────────────────────────────────────────────────────────┐
│  SOFTWARE (dev machine)                                             │
│  compiler (src/) · libraries (lib/) · asset pipeline (tools/)       │
│  produces: game.rom + game.pak                                      │
└───────────────────────────────┬─────────────────────────────────────┘
                                │ game.rom / game.pak
                ┌───────────────┼────────────────┐
                ▼               ▼                ▼
       ┌────────────────┐ ┌────────────┐ ┌───────────────────┐
       │ FIRMWARE       │ │ pc_emu.exe │ │ browser sim       │
       │ (ESP32-S3)     │ │ (desktop)  │ │ (WASM, no install)│
       │ Arduino shim   │ │ CLI shim   │ │ JS shim           │
       └───────┬────────┘ └─────┬──────┘ └─────────┬─────────┘
               │                │                  │
               └────────────────┼──────────────────┘
                                ▼
          SHARED CORE: emu.cpp (CPU) + ppu.cpp (PPU) + apu.cpp (APU)
                 compiled three ways, one ISA, no drift
                                │
                                ▼ (firmware only)
                      ┌────────────────────┐
                      │ HARDWARE           │
                      │ 1-2 ESP32-S3 · TFT │
                      │ buttons · speaker  │
                      └────────────────────┘
```

Only the bottom box (**hardware**) is physical. The firmware, the shared core and the two
software-only hosts (`pc_emu`, the browser simulator) are the same code inside three different host
shims. A game compiled once (`game.rom`) runs unmodified on all three.

## Hardware

A carrier board with sockets for two ESP32-S3-DevKitC-1 boards: a 1.8" ST7735 TFT (driven through
`TFT_eSPI` over SPI), nine buttons (4-direction, A/B/X/Y and DEBUG, active-low with `INPUT_PULLUP`), a
MAX98357A I2S amplifier and speaker, a microSD module (wired; the firmware still keeps its files in
LittleFS on the internal flash, see [Firmware](firmware.md#storage)) and an 18650 cell behind a
charger and boost module. The board in the first socket (U1) runs the CPU and the APU, the board in
the second socket (U2) the PPU. A switch holds U2 in reset, and U1 then runs everything and drives
the TFT through a buffer that is closed in two-chip mode, so the two boards never drive the same
lines. Pin assignments: [`firmware/src/hw_pins.h`](../firmware/src/hw_pins.h).

## Firmware

A PlatformIO/Arduino project (`firmware/`) that boots the shared core on the ESP32-S3. It does not
contain a second copy of the emulator: `firmware/src/emu_shim.cpp`, `ppu_shim.cpp` and `apu_shim.cpp`
`#include` the real `emulator/*.cpp`, so the firmware and the desktop and browser hosts compile from
**one source file each**, not a fork. `main.cpp` is the Arduino `setup()`/`loop()`: it mounts
LittleFS, lists the `.rom` files, boots `/menu.rom`, reads the buttons, runs one frame of CPU
emulation, pushes the result to the display (skipping the push when the frame is unchanged, since
the `pushImage` SPI transfer is the most expensive part of a frame) and plays audio through the I2S
amplifier from a task on the other core.

**One or two chips.** As one board the firmware does everything (CPU, PPU, APU). As a pair it splits
into a `cpu` board (game logic, audio, inputs) and a `ppu` board (display), linked by SPI. The CPU to
PPU command stream (see [PPU](#ppu)) is the same bytes in both setups: a function call on one board,
an SPI transfer on two. With two chips the `ppu` board composes and pushes each frame while the `cpu`
board runs the next frame's logic, so the two overlap. Full detail: [docs/firmware.md](firmware.md).

## The shared core

`emulator/emu.cpp` (the CPU), `emulator/ppu.cpp` (the PPU) and `emulator/apu.cpp` (the APU) are the
emulator itself. They compile three ways with **zero source drift**:

| Build | Entry point | Used by |
|---|---|---|
| Native C++ (static) | `emulator/pc_emulator_main.cpp` | `pc_emu.exe`, the desktop test harness |
| Native C++ (Arduino) | `firmware/src/emu_shim.cpp` / `ppu_shim.cpp` / `apu_shim.cpp` (each `#include`s the real `.cpp`) | the ESP32-S3 handheld |
| Emscripten/WASM | `emulator/emu_wasm.cpp` | the browser simulator |

All three units run on all three hosts, including real audio on the ESP32. On a two-chip firmware
build the Arduino row splits: the `cpu` board runs `emu.cpp` and `apu.cpp`, the `ppu` board runs
`ppu.cpp`, and the command stream between them crosses an SPI wire
([firmware.md](firmware.md#one-or-two-chips-the-build-configs)).

Each entry point supplies its own thin **host shim**: a syscall handler (ROM listing, save/load,
asset streaming; see [Syscalls](syscalls.md)), a way to load a `.rom` into `memory[0]` and a way to
show the finished frame. None of that logic lives in the core, which only executes instructions,
composes graphics and synthesizes sound. Every decision about the outside world (flash, a dropped
file or a command-line argument; a TFT, a canvas or a `.ppm` file) belongs to the host. This is why
the same ROM runs the same everywhere: what could drift (the ISA, the compositor, the synthesizer) is
compiled from identical source for every target, and what legitimately differs (storage, display) is
behind a small, explicit seam.

### CPU

A custom 16-bit CPU: 8 general-purpose registers (`R0`-`R7`; by convention `R6` is the frame pointer
and `R7` the stack pointer), a 64 KB little-endian byte-addressed memory space, and flags
(zero/sign/carry in bits 0-2). [docs/memory-map.md](memory-map.md) has the address space and the
calling convention.

Instructions are fixed-width 16-bit words with three encodings (`src/backend/emu_isa.py`):

- **R-type:** `opcode:5 reg1:3 reg2:3 size:1 lower:1 (reserved:1) unused:2`, for register/register
  ALU operations (`ADD`, `SUB`, `AND`, `CMP`, ...) and `MOV`.
- **M-type:** `opcode:5 reg1:3 base_reg:3 size:0 lower:1 mem:1 abs:1` plus a 16-bit trailing
  displacement or address, for memory operations (`LDR`/`STR`/`LDROFF`/`STROFF`): either
  **base+offset** or, with the `abs` bit set (`pack_m_type_abs`), an **absolute address** (the base
  register is ignored).
- **I-type:** `opcode:5 reg1:3 ...` plus a trailing 8- or 16-bit immediate, for `LDI`, jumps and `CAL`.

The opcode field is 5 bits (32 slots) and **all 32 are in use**, so the ISA has no room for a new
top-level instruction. New behaviour comes as a mode bit on an existing opcode that still has a spare
header bit: the `abs` bit above made absolute addressing, and a register mode of `JMP` made the jump
table behind `switch`.

Opcodes: `NOP HLT LDI_LO LDI_HI LDI STRI STR LDR MOV ADD SUB AND OR XOR SHL SHR CMP JZ JNZ JS JNS JC
JNC JMP PSH POP CAL RET LDROFF STROFF MUL DIV` (`src/backend/emu_isa.py`).

### PPU

A tile, sprite and text compositor modelled on the NES 2C02 (`emulator/ppu.cpp`, `ppu.h`). It is a
**separate unit** from the CPU, with its own ~56 KB graphics RAM
([docs/memory-map.md](memory-map.md#ppu-graphics-ram) has the regions). The CPU never reads or writes
that RAM directly: each frame it builds a small **command stream** (`lib/ppu.lib`) and hands it to the
PPU as a byte buffer:

```
0x01 SET_REG [reg:1][val:2]              0x04 TEXT    [x,y,w,h][w*h x {glyph,fg,bg}]
0x02 OAM     [count:1][count x sprite]   0x05 PAL     [first:1][count:1][count x rgb565:2]
0x03 TM_EDIT [x,y,w,h][w*h tiles]        0x06 PRESENT []
```

`ppu_receive()` copies that buffer in and executes it. Bulk art (tilesets, sprite sheets, palettes)
skips the command stream and goes straight into PPU RAM through `ppu_write()` (behind `sys_ppu_dma`
and `sys_ppu_upload`). Everything else follows from one invariant: **the PPU never touches CPU memory
(`cpu_instance.memory`)**. On one chip, crossing the bus is a function call and a `memcpy`; on two
chips the *same bytes* cross an SPI wire to a second ESP32-S3 running `ppu.cpp`, with no change to any
game ([firmware.md](firmware.md#one-or-two-chips-the-build-configs)).

Each frame the PPU composes in a fixed order, **background tilemap → sprites → text plane**, into an
indexed framebuffer, and converts it through its 256-entry RGB565 palette on `PRESENT`. Collision is
deliberately **not** part of the PPU: the CPU keeps its own resident tile grid and a `tile_flags`
property table and queries them directly (`map_solid_at`, in `lib/map.lib`). The PPU's tilemap is a
*rendering* structure and the CPU's grid a *simulation* structure, and they may describe the same
world differently (for example one tile id per PPU slot against a coarser solid/not-solid bit).

### APU

A sound unit modelled on the NES 2A03 (`emulator/apu.cpp`, `apu.h`), the PPU's twin. It owns its own
state (4 voices: two pulse, a triangle and a noise), and the CPU drives it the same way: a byte
**command stream** submitted with the `sys_apu_submit` syscall. One deliberate difference from the
PPU: audio commands apply **immediately** (they write live voice registers). There is no "present"
latch, because audio is a continuous stream, not a per-frame image.

The APU is a **software synthesizer**: from the resident voice state it renders 16-bit mono samples
at 22050 Hz on demand. The CPU never computes a waveform; it writes registers a few times a frame and
the synthesizer runs freely in between. Everything is integer or fixed-point, so a rendered second of
audio is byte-identical on every host (the audio counterpart of the PPU's checksummed framebuffer).
Expression lives in **instruments**: per-frame macro tables (volume, duty, arpeggio) plus vibrato and
slides, stepped on a 60 Hz tick inside the APU. The song sequencer and the SFX channel arbiter run on
the CPU side (`lib/music.lib`), not in the APU. The split mirrors real consoles (a sound chip and a
software music driver) and keeps the per-sample work native while the light per-row sequencing stays
in the game. On the handheld the APU runs in a task on its own core and feeds the I2S amplifier; with
two chips it stays on the CPU board (audio is local and free-running, so it needs no cross-chip
synchronization) and only the *video* command stream crosses the wire
([firmware.md](firmware.md#audio)).

## Software (the development machine)

### Compiler (`src/`)

Hand-written, with no third-party parser or code-generation libraries. The pipeline
(`src/compiler/compiler.py`):

```
game.txt + includes ─┬─▶ Tokenizer (regex-NFA)  ─▶ Parser (recursive descent) ─▶ AST
                     │                                                          │
                     └─ include splicing (no linker: each file parsed once, ────┘
                        merged into one ProgramNode; duplicate top-level names
                        across included files are a hard "Link Error")
                                                                                ▼
                                                        class_expander (monomorphizes `class`
                                                        into plain globals + mangled functions)
                                                                                ▼
                                                        SemanticAnalyzer (types, scopes,
                                                        address-taken analysis for codegen)
                                                                                ▼
                                                        TACGenerator (AST -> three-address IR)
                                                                                ▼
                                                        Optimizer (constant folding and
                                                        propagation, dead-store elimination,
                                                        copy-chain collapsing, ...)
                                                                                ▼
                                                        EmuBackend (linear-scan register
                                                        allocator -> ISA instruction emission)
                                                                                ▼
                                                                           game.rom
```

`include "path";` is handled before tokenizing (a regex strip and a recursive file walk) and is a
pure splice, not a linker step. There is no relocation or symbol resolution across files, so two
included files that both define a function with the same name is a compile-time `Link Error`, not a
silent last-one-wins. A small prelude of hardware constants (`SCREEN_WIDTH`, `SCREEN_HEIGHT`,
`INPUT_ADDR`) is injected as `const`s ahead of every program, so they match `emulator/definitions.h`
by construction.

`main.py` calls `src/compiler/compiler.py:main()`, the command-line interface
(`python main.py game.txt --save-rom name`). Useful debug flags:
`--print-tokens/-ast/-tac/-optimized-tac/-alloc/-emit`, `--no-optimize`.

This is the overall shape only. The language itself (grammar, types, every syntax quirk) is in
[docs/language.md](language.md). What happens *inside* each stage (the TAC IR's `Var` identity
rules, the optimizer's passes, the register allocator, and the backend's code emission with its byte
and word handling, addressing-mode quirks and known limitations) is in [docs/compiler.md](compiler.md).

### Libraries (`lib/`)

`.lib` files are plain EMU16 source, `include`d like any other file; there is no special library
format. [docs/libraries.md](libraries.md) has the per-function reference.

### Asset pipeline (`tools/`)

Python, standard library only (`tools/png.py` is a hand-written indexed-PNG reader, so there is no
Pillow dependency). It turns hand-drawn art and painted tilemaps into the `.pak` a ROM streams from at
runtime. See [docs/tools.md](tools.md) and [docs/file-formats.md](file-formats.md).

### The two software-only hosts

- **`pc_emu.exe`:** a native, one-shot command-line harness. It loads a ROM, runs N frames, writes the
  framebuffer to a `.ppm` and prints a register, instruction and checksum summary. No display, no
  interaction: it is built for scripted regression testing. [docs/pc-emulator.md](pc-emulator.md).
- **The browser simulator** (`simulator/`): an interactive target that needs no install. Drop a `.rom`
  (and its `.pak`) into the page and watch it run, with an FPS cap, a CPU instruction budget slider
  and live CPU and PPU memory viewers. [docs/simulator.md](simulator.md).

Both run the same `emu.cpp`, `ppu.cpp` and `apu.cpp` as the firmware, built natively or as WASM. They
exist so a game can be developed and regression-tested without the hardware, not because they run a
different emulator.
