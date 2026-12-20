# EMU16

[![tests](https://github.com/hamxxaa/emu16/actions/workflows/test.yml/badge.svg)](https://github.com/hamxxaa/emu16/actions/workflows/test.yml)
![license](https://img.shields.io/badge/license-MIT-blue)
![dependencies](https://img.shields.io/badge/dependencies-none-brightgreen)
![runs on](https://img.shields.io/badge/runs%20on-ESP32%20%C2%B7%20WASM%20%C2%B7%20native-orange)

A homebrew game platform built from scratch: a custom 16-bit CPU, a C-like compiler that targets it,
a NES-style tile and sprite PPU, a 4-voice chiptune APU with its own music language, an ESP32-S3
handheld and a browser simulator, all in one repository and all running the same core. Write a game
once; run it on the handheld, in a terminal or in a browser tab.

<p align="center">
  <img src="docs/media/arena_gameplay.gif" alt="The arena demo: PPU-rendered combat, multi-map warps and a talking NPC" width="300">
  <img src="docs/media/arena-on-esp.jpeg" alt="arena.rom on a single ESP32-S3" width="230">
  <img src="docs/media/arena_two_chip.jpeg" alt="arena.rom on two ESP32-S3 boards with audio" width="230">
</p>
<p align="center"><sub>The same <code>arena.rom</code>, unmodified: in the browser simulator (left), on one ESP32-S3 (middle) and on two ESP32-S3 boards with audio (right).</sub></p>

| | |
|---|---|
| **Language** | C-like: types, structs, classes, arrays, pointers, strings, bitwise and shift operators, `if`/`else`, `while`/`for`, `switch` (O(1) jump table), `const`, inline asm |
| **Compiler** | Hand-written: regex-NFA lexer → recursive-descent parser → TAC IR → optimizer → linear-scan allocator → `.rom` |
| **CPU** | Custom 16-bit, 8 registers, 64 KB little-endian address space |
| **PPU** | Separate NES-2C02-style tile, sprite and text unit with its own graphics RAM |
| **APU** | Separate NES-2A03-style 4-voice sound unit: 2 pulse, triangle and noise voices, instrument macros (volume, duty, arpeggio), vibrato and slides, a song sequencer and an MML text compiler |
| **Hardware** | Two ESP32-S3 boards on a carrier board: one runs the game and the sound, the other draws the screen; a switch makes it a one-chip console |
| **Targets** | ESP32-S3 handheld · desktop emulator (`pc_emu`) · browser WebAssembly simulator |
| **Assets** | Draw in [LibreSprite](https://libresprite.github.io/), paint tilemaps as PNGs, stream everything from a `.pak` |

## Quick start

```bash
make pc_emu wasm                                       # build the desktop emulator and the WASM core
python tools/build_game.py arena                       # ROM + asset pack -> build/roms/arena.rom, .pak
pc_emu.exe --rom build/roms/arena.rom --frames 60      # run headless -> build/pc_emulator/frame.ppm
cd simulator && python -m http.server                  # or play it in a browser tab
```

```bash
make test      # compile and run the full regression suite
make verify    # headless WASM cross-check: the browser core must match pc_emu bit for bit
make song_render && python tools/mml.py assets/music/showcase.mml --preview   # hear the APU
make flash-auto && make uploadfs   # flash the handheld (needs PlatformIO)
```

Requirements: Python 3.7+ · GCC/MinGW (`pc_emu`) · Emscripten (WASM) · Node (WASM check) ·
PlatformIO (firmware). The full command reference for each target is in
[docs/pc-emulator.md](docs/pc-emulator.md), [docs/simulator.md](docs/simulator.md) and
[docs/firmware.md](docs/firmware.md).

## Architecture

Only the handheld is physical. Everything else is the same emulator core inside a different host:

```mermaid
graph TD
    subgraph Software ["Software & Toolchain (Dev Machine)"]
        Compiler["Custom Compiler<br/>(main.py)"] -->|Generates| ROM[".rom (Code)"]
        Tools["Asset Pipeline<br/>(tools/...)"] -->|Packs| PAK[".pak (Assets)"]
    end

    subgraph Core ["Shared Core (Zero Source Drift)"]
        CPU["CPU Core<br/>(emu.cpp)"]
        PPU["PPU Compositor<br/>(ppu.cpp)"]
        APU["APU Synth<br/>(apu.cpp)"]
        CPU -- "Command Stream + DMA<br/>(no direct RAM access)" --> PPU
        CPU -- "Command Stream<br/>(no direct state access)" --> APU
    end

    subgraph Hosts ["Host Platforms (thin shims)"]
        WASM["Browser Simulator<br/>(WASM)"]
        PC["Desktop Emulator<br/>(pc_emu.exe)"]
        ESP["ESP32 Firmware<br/>(Arduino / C++)"]
    end

    ROM --> WASM
    ROM --> PC
    ROM --> ESP
    PAK --> WASM
    PAK --> PC
    PAK --> ESP

    WASM --> CPU
    PC --> CPU
    ESP --> CPU

    subgraph Hardware ["Physical Hardware"]
        Device["ESP32-S3 Handheld<br/>(TFT, buttons, speaker, 18650)"]
    end
    ESP --> Device

    classDef core fill:#e1f5fe,stroke:#0288d1,stroke-width:2px;
    class CPU,PPU,APU core;
```

- **Hardware:** a carrier board with sockets for two ESP32-S3-DevKitC-1 boards, a 1.8" TFT, an I2S
  amplifier and speaker, nine buttons, a microSD module and an 18650 cell with its charger. With both
  boards running, the first runs the CPU and the APU and the second the PPU, linked by SPI at 40 MHz.
  A switch holds the second board in reset, and the first then drives the screen itself through a
  buffer that keeps the two boards off each other's lines. Pins:
  [`firmware/src/hw_pins.h`](firmware/src/hw_pins.h); the board: [docs/hardware/](docs/hardware/carrier-board.md).
- **Firmware:** a PlatformIO/Arduino project (`firmware/`) that boots the shared core on the ESP32.
  It contains no second emulator: `emu_shim.cpp`, `ppu_shim.cpp` and `apu_shim.cpp` `#include` the real
  `emulator/*.cpp`. The CPU to PPU seam is a command stream, so the same bytes are a function call on
  one chip and an SPI transfer on two. One image goes on both boards and picks its role at boot
  ([docs/firmware.md](docs/firmware.md)).
- **Shared core** (`emulator/emu.cpp`, `ppu.cpp`, `apu.cpp`): the CPU, PPU and APU emulation, compiled
  three ways (native for `pc_emu`, Arduino for the firmware, Emscripten for the browser) from the same
  source. This is why one `.rom` runs and sounds the same everywhere.
- **Software:** the compiler (`src/`), the libraries (`lib/`) and the asset pipeline (`tools/`), which
  run on the development machine and produce a `game.rom` and a `game.pak`.

The CPU's instruction set and encoding, the PPU and APU command protocols and the compiler's pipeline,
stage by stage, are in **[docs/architecture.md](docs/architecture.md)**.

## Making a game

**New here? Start with the walkthrough.** **[docs/making-a-game.md](docs/making-a-game.md)** builds a
complete side-view mining game, the digger _Deeper_, from an empty screen to torchlight, ore, a shop,
hazards, sound and saved progress, one runnable chapter at a time. The rest of this section is a short
tour of the pieces it uses.

One example covers most of the language:

```c
include "lib/io.lib";
{
    var byte pal[3] = {1, 2, 4};            // arrays; initializer list is baked into the ROM
    int add(int a, int b) { return a + b; }

    int main() {
        var int x = 0;
        while x < SCREEN_WIDTH {             // parens around conditions are optional
            if (x & 1) == 0 {               // bitwise binds TIGHTER than == (no C gotcha;
                x = x + 1;                   // the parens are convention, not required)
            }
            x = x + 1;
        }
        var int p = &x;                     // pointers: & address-of, * dereference
        return *p;
    }
}
```

Types: `int` (16-bit), `byte`, `bool`, `void`, `struct` (data-only, byte-packed) and compile-time
`class` (monomorphized into plain globals and functions: composition, `self.field`, no inheritance).
`const NAME = <expr>;` folds to a literal at compile time. `include "path";` splices a file's source
in. There is no separate linker, so two included files defining the same name is a compile error, not
a silent clash. Full language reference (grammar, operator precedence, every quirk):
**[docs/language.md](docs/language.md)**; real programs: `examples/`.

**The PPU draws.** Each frame the game builds a small command buffer (`lib/ppu.lib`: scroll, sprites,
text) and hands it to the PPU with `ppu_present()`; bulk art streams straight from the `.pak` into PPU
RAM. `lib/scene.lib` shows the resident world on the screen: a follow camera, tilemap streaming for
worlds bigger than one screen and Y-sorted sprites. `lib/map.lib` owns the world itself:
`map_load(pak_id)` swaps the whole resident world (with its own tileset, spawns, warps and entry
points) at runtime and answers tile-collision queries (`map_solid_at`). The other libraries: `io.lib`
(input, peek and poke), `sys.lib` (every host syscall), `game.lib` (random numbers and AABB
collision), `anim.lib` (animation clips), `platform.lib` (side-view gravity, walking and jumping) and
`event.lib` (256 save-backed flags for one-time triggers and branching dialog). Each library has one
job; the per-function reference is **[docs/libraries.md](docs/libraries.md)**.

**The APU plays.** A separate 4-voice sound unit (`lib/apu.lib`): define **instruments** as per-frame
macro tables (volume, duty, arpeggio) with vibrato and slides, and trigger notes. `lib/music.lib`
plays whole songs: a sequencer with a groove table and an SFX arbiter (an effect borrows a music
channel, then the music resumes). Songs are written in **MML** text and added to the game's recipe as
a `song` row; `music_load_song(pak_id, …)` streams a track from the `.pak`, so a map theme and a fight
theme are one call apart. `python tools/mml.py song.mml --preview` renders a song through the real
synth core and plays it at once. **[assets/music/showcase.mml](assets/music/showcase.mml)** teaches
the whole format: every line demonstrates one feature, with a comment.

**Assets:** draw in LibreSprite (indexed mode), export PNG+JSON, and list everything the game packs in
one recipe, `assets/<game>/<game>.assets`. `python tools/build_game.py <game>` imports the sprites,
builds the maps and songs, packs the `.pak`, writes the ids the source includes and compiles the ROM.
Tilemaps are painted as indexed PNGs (1 pixel = 1 tile): a `bake` row compiles one map into the ROM,
a `maps` row packs a whole folder of maps, loaded at runtime and linked by warps. Tool usage and file
formats: **[docs/tools.md](docs/tools.md)** and **[docs/file-formats.md](docs/file-formats.md)**.

**Talking to the host:** a ROM asks the host to list ROMs, save and load, stream an asset or drive
the PPU through a *syscall*: it writes a number to `SYSCALL_PORT` and gets the result in `R0`. Full
table: **[docs/syscalls.md](docs/syscalls.md)**.

## Documentation

| Doc | Covers |
|---|---|
| [docs/making-a-game.md](docs/making-a-game.md) | The walkthrough: a complete game, chapter by chapter. |
| [docs/architecture.md](docs/architecture.md) | The four layers in depth: hardware, firmware, the shared CPU, PPU and APU core, the compiler pipeline. The CPU's instruction set and encoding, the PPU and APU command protocols. |
| [docs/language.md](docs/language.md) | The language reference: grammar, types, operator precedence (and where it differs from C), control flow, structs and classes, inline asm. |
| [docs/compiler.md](docs/compiler.md) | Compiler internals: the TAC IR and its `Var` identity rules, semantic analysis, class monomorphization, the optimizer's passes, the register allocator and the backend's code emission (byte and word handling, ISA constraints, known limitations). |
| [docs/memory-map.md](docs/memory-map.md) | The CPU address space (down to what is inside DATA and why) and the PPU's graphics RAM, region by region. The calling convention. |
| [docs/syscalls.md](docs/syscalls.md) | Every syscall: arguments, result, differences between hosts. |
| [docs/file-formats.md](docs/file-formats.md) | `.rom`, `.pak` (EPAK), map blobs and save files, byte by byte, and how they move from build to device. |
| [docs/libraries.md](docs/libraries.md) | Every function in `lib/*.lib`, library by library. |
| [docs/tools.md](docs/tools.md) | Every script in `tools/`: usage, flags, what each one writes. |
| [docs/simulator.md](docs/simulator.md) | The browser simulator: build, JavaScript structure, debug and memory viewer. |
| [docs/pc-emulator.md](docs/pc-emulator.md) | `pc_emu.exe`: command-line flags, output and how the regression suite uses it. |
| [docs/firmware.md](docs/firmware.md) | The ESP32-S3 firmware: boot, main loop, the one- and two-chip builds, storage, syscall handler, audio. |
| [docs/hardware/carrier-board.md](docs/hardware/carrier-board.md) | The carrier board: the one- and two-chip modes, the inter-chip link, power, the layout and its design rules. |
| [docs/hardware/building.md](docs/hardware/building.md) | Building the board: the KiCad files and generators, the checks, the fabrication files, the breadboard build and bring-up. |
| [bench/README.md](bench/README.md) | The benchmark of the `v0.9-prototip` baseline: the load ROM, the scripts and the results. |

## Directory layout

```
src/         compiler: lexer · parser · analyzer · codegen · optimization · backend
emulator/    the shared core (emu.cpp CPU, ppu.cpp PPU, apu.cpp APU, definitions.h), the PC harness,
             the WASM bridge and song_render.cpp (native .song -> .wav preview)
firmware/    ESP32-S3 PlatformIO project (main.cpp, hw_pins.h, the *_shim.cpp includes); data/ holds
             the ROMs and asset packs that go on the device
simulator/   browser simulator: HTML/JS over the WASM core (display, CPU/PPU debug panels, audio
             through an AudioWorklet: apu.js + apu-worklet.js)
lib/         io · sys · ppu · map · scene · game · anim · platform · event · apu · music (.lib)
tools/       build_game.py (recipe -> ROM + .pak + ids include; runs the tools below) ·
             png.py + image_import.py (LibreSprite -> assets) · pack_assets.py (.pak) ·
             pixel_map.py + map_set.py (tilemaps: one map, or a set) · mml.py (MML -> .song)
examples/    arena.txt (PPU scene: multi-map world, collision, combat, a talking NPC), menu.txt (home
             screen), block_blast.txt (brick-breaker with a pak-loaded song and SFX), tutorial/ (the
             walkthrough game, chapter by chapter); generated/ holds the asset-id includes that
             tools/build_game.py writes
assets/      the sources of each game's assets: <game>/<game>.assets (the recipe), its palette,
             sprites/, maps/, music/; assets/music/ holds songs that belong to no game (start with
             showcase.mml)
docs/        reference documentation (table above); media/ holds the README's pictures
hardware/    the carrier board: KiCad project (emu16/, with fab/ holding each revision's Gerbers), the
             generators in tools/, the breadboard build page and the bring-up test program
bench/       the benchmark of the v0.9-prototip baseline
tests/       regression sources and tool tests, run by run_tests.py and verify_wasm.js
```

The command-line entry points sit at the top: `main.py` (the compiler), `run_tests.py`,
`verify_wasm.js` and the `Makefile`.
