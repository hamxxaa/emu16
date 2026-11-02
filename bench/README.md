# EMU16 benchmark v1

A measuring instrument for the frozen prototype (`v0.9-prototip`). It is a parameterized synthetic
load ROM plus host-side scripts. The ROM replays a fixed list of steps, and each step generates a
known amount of PPU traffic, CPU work, asset loading or one CPU kernel per frame. The scripts
measure what each step costs, under `pc_emu` and on the ESP32, down to the individual phases of a
frame (VM, compose, convert, push, the inter-chip wire, ...), and record which instructions and
instruction pairs each step executes. Three real games are measured the same way. Everything lives
in `bench/`, and the ROMs are compiled and run from a separate checkout of the tag.

What it is for: comparing a later version against this baseline. Compiler optimizations show up as
fewer instructions per frame (`pc_emu`, exact and hardware-free), VM and firmware optimizations as
less time per instruction or per phase (ESP32), and every step's checksums prove the optimized
system still computes the same thing.

## Files

| File | Purpose |
|---|---|
| `schedule.json` | The step list (single source of truth): order, axis values, frame counts, separator burn. |
| `gen_schedule.py` | Validates `schedule.json`, writes `schedule.gen.txt` (const arrays `bench.txt` includes) and the raw blobs + manifest of `bench.pak`. |
| `schedule.gen.txt` | Generated; do not edit. |
| `bench.txt` | The benchmark ROM (EMU16 language). Bakes its own palette and generates its patterns at boot; `bench.pak` holds only the load axes' assets. |
| `kernels.txt` | The CPU kernels of the `kern` axis and their 32-bit output digest, included by `bench.txt`. |
| `layout_pad.gen.txt` | Generated; padding declared before every other global (empty by default, see the layout test). |
| `run_pc.py` | Builds and runs everything from the tag worktree under `pc_emu` (ROM + `bench.pak`, plus the real games), then writes `pc_emu.csv`, `pc_games.csv`, `opcodes.csv` and `rom_sizes.csv` in `results/v0.9/`. |
| `capture_serial.py` | Records every connected board's serial output at once (`make bench-capture`). |
| `parse_serial.py` | Splits saved ESP32 serial logs into steps (one log, or n runs of the same configuration aggregated to medians), then writes `results/v0.9/esp32_<config>.csv`. |
| `test_parse_serial.py` | Self-test for `parse_serial.py` on synthetic logs of all three boards (no hardware needed). |
| `plot.py` | Draws every figure from the result CSVs into `results/v0.9/figures/`. |
| `frame_model.py` | Frame-time model: checks how much of each frame the measured phases explain and predicts unmeasured configurations (DMA push on either board, change detection) into `results/v0.9/frame_model.csv`. |
| `row_change.py` | How many framebuffer rows change per frame in each step and game (pc_emu `--row-stats`), and how much of the push a partial (changed-rows) push would save, into `results/v0.9/row_change.csv`. |
| `results/v0.9/` | Baseline CSVs for `v0.9-prototip`. `esp32_cpu_default_build.csv` (+ its raw log in `logs/`) is an earlier two-chip run of the default, non-profiling build over the first 29 steps, kept as the reference for the profiling builds' overhead. |

Everything is stdlib-only Python 3, except `capture_serial.py` (pyserial, which PlatformIO's own
Python ships) and `plot.py` (matplotlib + SciencePlots).

## What a run looks like

Steps run in schedule order. Each step has two parts:

1. **Separator** (`sep_frames` = 90 frames). The first frame restores the palette, clears the text
   plane and draws the step label (for example `05 SPR_64`). Every later frame runs a fixed CPU burn
   of `sep_burn` = 4000 loop iterations (96,145 instr/frame, under the core's 100k cap) and changes
   nothing on screen. A separator is the heaviest thing in the run but displays a static image, so
   it gives a unique signature in every serial format: the highest emulate time, the longest frame
   on the PPU chip, and (single chip) no TFT push.
2. **Measured part** (the step's own `frames`, 300–1600). A load step first reads one `bench.pak` asset
   (`load_ram` bytes into CPU memory with `sys_asset_load`, `load_ppu` bytes into unused PPU pattern
   slots with `sys_ppu_dma`). Then each frame emits, in this order: scroll (`SET_REG` ×2), a
   `TM_EDIT` of `tile` ids, a `PAL` of `pal` entries, a `TEXT` of `text` cells, `spr` bouncing
   sprites (OAM), `cpu` iterations of the burn loop, `kern_reps` repetitions of the step's CPU
   kernel, then `PRESENT`. An axis at 0 does nothing. Every emitted value changes each frame, so the
   screen changes every frame unless all PPU axes are 0. Loads and kernels never change the screen.

The frame-rate cap is lifted: the ROM calls `sys_set_fps(1000)` at boot, so every frame takes
exactly as long as its work and differences below the 16 ms pacing target stay visible. Each step's
frame count is sized so the step lasts several seconds on the hardware even in its fastest
configuration (a static single-chip frame takes ~4 ms), which gives every step enough `PROF` windows.

A kernel step folds all of its outputs into a 32-bit digest: every kernel's return value, every
sorted array (`K_SORT`), every per-box overlap count (`K_AABB`), and at the end of the step the arrays
the stateful kernels write (`K_NEST`'s grid, `K_MEM`'s structs and byte copy). The next separator
draws the digest in hex under its label, so the framebuffer checksum of that separator frame
(`result_checksum`) changes if a kernel computes anything different, anywhere in its output.

After the last step, a final `DONE` separator runs, and then `main` returns the number of steps.
Under `pc_emu` that is `RESULT return=47`. On hardware the CPU halts and the DONE screen stays up.

The ROM reads no input and no clock, and its seeds and pak contents are fixed. Every run executes the
same instructions and produces the same framebuffers on every host.

**Address independence.** No output is derived from an address or from uninitialized memory, so the
checksums depend only on what the program computes, not on where the compiler places data. A
compiler change that moves globals around (as most optimizations do) therefore keeps every checksum,
and a changed checksum means the program computes something different. `run_pc.py --layout-test`
checks this: it recompiles with 1, 2, 64 and 1000 bytes of padding in front of every global and
requires all 47 steps to produce the same checksums.

## Axes and steps

One factor at a time: step 0 (`IDLE`, all axes 0) is the shared baseline. Each axis is then swept
with all other axes at 0. Three combined scenarios capture interactions.

| Axis | Meaning | Levels |
|---|---|---|
| `spr` | moving 16×16 sprites per frame (OAM entries) | 8, 16, 32, 48, 64 |
| `tile` | background tiles rewritten per frame (`TM_EDIT`) | 16, 64, 128, 256, 512, 1024 |
| `scroll` | background scroll speed, px/frame (`SET_REG` scroll_x) | 1, 2, 4 |
| `pal` | palette entries rewritten per frame (`PAL`, entries 1..n) | 16, 64, 255 |
| `text` | text-plane cells rewritten per frame (`TEXT`) | 40, 160, 320 |
| `cpu` | iterations of a pure arithmetic/memory loop (24 instr each) | 208, 416, 833, 1250, 1875 (≈ 5k, 10k, 20k, 30k, 45k instr) |
| `load_ram` | bytes read from `bench.pak` into CPU memory per frame (`sys_asset_load`) | 256, 1024, 4096 |
| `load_ppu` | bytes streamed from `bench.pak` into PPU RAM per frame (`sys_ppu_dma`) | 256, 1024, 4096 |
| `kern` + `kern_reps` | one CPU kernel (below), run `kern_reps` times per frame | one step per kernel, sized to ~7–20k instr/frame |

| Scenario | spr | tile | scroll | pal | text | cpu |
|---|---|---|---|---|---|---|
| `S_LIGHT` | 8 | 16 | 1 | 4 | 20 | 208 |
| `S_MEDIUM` | 24 | 64 | 1 | 16 | 40 | 416 |
| `S_HEAVY` | 64 | 256 | 2 | 64 | 160 | 833 |

Hardware limits cap the axes: OAM holds 64 sprites, the tilemap has 32×32 = 1024 cells, `PAL`
rewrites at most 255 entries, and the text plane has 20×16 = 320 cells. `gen_schedule.py` rejects a
step that breaks these limits, or whose per-frame command stream does not fit the PPU's 2048-byte
command buffer. Byte counts come from the wire format in `lib/ppu.lib`: `SET_REG` 4, `OAM` 2+6n,
`TM_EDIT` 5+n, `TEXT` 5+3n, `PAL` 3+2n, `PRESENT` 1. Run `python bench/gen_schedule.py --check` to
print each step's byte count.

Loading every frame is not something a game does (games load on room or scene changes). It is how
the benchmark gets a clean per-byte cost of the storage read and, on two chips, of bulk data crossing
the wire, from which the stall of any real load follows. The load axes are optional in
`schedule.json` and default to 0.

### CPU kernels

The `cpu` axis runs one simple loop. The kernels (`kernels.txt`) each stress one code pattern that a
compiler or VM optimization targets, so a change to one pattern shows up in its own step:

| Step | Pattern | What it exercises |
|---|---|---|
| `K_LOOP` | tight counted loop, one-add body | loop overhead: compare + conditional branch |
| `K_NEST` | three nested loops over an 8×8 grid, 2D indexing | index arithmetic, multiply by a constant stride |
| `K_CALL` | many calls to tiny functions (`min`, `max`, `clamp`, `dist`) | call/return/argument overhead; inlining |
| `K_RECUR` | recursive `fib(7)` | call depth and stack traffic |
| `K_SW_DENSE` | 16-case switch on consecutive values | the jump table's best case |
| `K_SW_SPARSE` | 8 cases spread over 1..300 | a 300-entry table for 8 targets |
| `K_SW_SMALL` | 2 cases + default | a table where an if/else would do |
| `K_MATH` | multiply, divide, modulo, constant multiply/divide, shifts | arithmetic lowering |
| `K_MEM` | struct-array field updates, byte-array copy | load/store patterns |
| `K_BRANCH` | if/else-if chain with `&&` / `||` conditions | branch codegen |
| `K_SORT` | LCG fill + insertion sort of 32 ints | a mixed, real-code workload |
| `K_AABB` | all-pairs overlap tests of 16 boxes | a collision pass, as `scene.lib` does |

Every kernel's outputs go into the step's digest, so an optimization cannot drop the work, and a
miscompile changes the step's `result_checksum`. `pc_emu.csv` gives each kernel's
`instr_per_rep` (instructions per repetition, the frame harness subtracted).

To change the schedule, edit `schedule.json` and rerun `run_pc.py` (it regenerates
`schedule.gen.txt`). Axis levels above 20 text cells must be multiples of 20, and above 32 tiles
must be multiples of 32, so that each axis maps onto one rectangular command. Load levels must be
one of the pak's asset sizes (256, 1024, 4096). `kern` names one of the kernels above and needs a
positive `kern_reps`.

## pc_emu measurements

```bash
python bench/run_pc.py
```

What it does:

1. Uses (or creates) a detached worktree of the tag at `../toy-compiler-v0.9`, and checks that its
   HEAD is the tag's commit and that its tracked files outside `bench/` are unmodified.
2. Regenerates `schedule.gen.txt`, copies the `bench/` sources into `<worktree>/bench/`, and compiles
   with the worktree's `main.py`. That way `include "../lib/..."` resolves to the tag's libraries.
   Builds `build/roms/bench.pak` next to the ROM with the worktree's `tools/pack_assets.py`.
3. Builds `<worktree>/pc_emu.exe` with the tag's Makefile flags, and `pc_emu_hist.exe` with the
   opcode histogram on (`-DEMU_OPCODE_HIST`, see [pc-emulator.md](../docs/pc-emulator.md#build)), if
   they are missing or `--rebuild` is passed.
4. Runs the whole ROM once. The run must halt with `return` equal to the number of steps.
5. Reruns the ROM to every step boundary (`--frames N`, in parallel) and differences the cumulative
   `instr` counts and opcode histograms.
6. Compiles the real games from the worktree's sources (`arena`, `block_blast`, and the walkthrough's
   final chapter as `deeper`, with its pak built the way [making-a-game.md](../docs/making-a-game.md)
   builds it) and measures frames 60–660 of each with no input.

Every run passes `--virtual-clock`, so ROMs that read `sys_time` (the games do) run identically
each time. Two consecutive runs produce byte-identical CSVs.

Options: `--out-dir DIR` writes the CSVs elsewhere (for a later version's results);
`--expect REF.csv` compares every step's `checksum` and `result_checksum` with a reference run and
fails on any difference; `--layout-test` runs the address-independence check above; `--no-games` skips
step 6; `--emu-src DIR` builds the pc_emu binaries from
another checkout's `emulator/` (only for trying instrumentation changes, since the result is then
not a pure tag measurement).

`pc_emu` counts one *batch* per `run_frame_instructions()` call. A batch ends at `PRESENT` or at the
100k-instruction cap. Boot (pattern generation + uploads, ~102k instructions) spills into one extra
batch before the first frame, and the script detects and skips it. No other frame may split. The
script checks that every step boundary lands exactly where the schedule puts it, by verifying the
separator's constant per-frame cost on both sides. It fails loudly otherwise, so `batches` always
equals `frames` in the CSV.

`results/v0.9/pc_emu.csv` columns:

| Column | Meaning |
|---|---|
| `instr_per_frame` | mean executed instructions per measured frame |
| `net_per_frame` | `instr_per_frame` minus the idle step's (the cost of the axis alone) |
| `instr_first_frame`, `instr_last_frame` | the step's first / last frame. The first frame also copies the step parameters, which adds ~100 instructions. |
| `cmd_bytes` | PPU command bytes per measured frame |
| `pct_of_60fps_budget`, `over_60fps_budget` | against 31,666 instr/frame = the ~1.9 M instr/s ESP32 VM throughput in `experiments/REPORT.md` ÷ 60 |
| `split_frames` | whether a sampled frame hit the 100k batch cap |
| `checksum` | FNV-1a 64 of the framebuffer after the step's last frame |
| `result_checksum` | the same after the next separator's first frame, which draws the step's 32-bit kernel digest |
| `instr_per_rep` | kernel steps: `net_per_frame` ÷ `kern_reps` |

A load step costs only the few instructions of the syscall call: the read itself is host work, so its
time shows only in the ESP32 measurements.

`results/v0.9/pc_games.csv` has one row per game: `instr_per_frame` over the measured window,
`pct_of_60fps_budget`, `batches` (equal to `frames` unless a frame hit the 100k cap) and the final
framebuffer `checksum`.

`results/v0.9/opcodes.csv` lists, for every step and every game (`scope`, `game:<name>` for games),
each executed opcode (`kind=op`) and each consecutive opcode pair (`kind=pair`, `first` then
`second`), most frequent first, with its `count`, `per_frame` and `share_pct` of that scope's total.
This is the input for choosing ISA and VM optimizations by how often their target actually runs.

`results/v0.9/rom_sizes.csv` gives each ROM's size (`rom_bytes`), its CODE size (`code_bytes`, the
image past 0x8000) and the initialized part of its DATA (`data_init_bytes`), for the benchmark and the
three games. Compiler optimizations that trade speed for size show up here.

### Per-unit CPU cost (v0.9, from the baseline)

| Work | Cost |
|---|---|
| harness per frame (idle: load and kernel checks + `cmd_reset` + empty OAM + `PRESENT`) | 165 instr |
| one moving sprite (move + bounce + `oam_set` + OAM bytes) | ~325 instr |
| one tile id (`TM_EDIT`) | ~31 instr |
| one palette entry (`PAL`) | ~62 instr |
| one text cell (`TEXT`) | ~76 instr |
| scrolling (any speed) | 183 instr, constant |
| one `cpu` loop iteration | 24 instr |
| one asset load call (any size) | 18–25 instr |

These are the CPU-side costs of *building* the command stream through `lib/ppu.lib`. The PPU's own
compose time is not an instruction count. It appears only in the ESP32 measurements.

## ESP32 measurements (on the hardware)

The firmware prints one rolling-average line about once per second, when `ENABLE_DEBUG_LOGS` is on
(it is on by default):

- single chip: `== FPS n | emulate x, convert+push y (us/frame) ==`
- two-chip `cpu` board: `== FPS n | emulate x us/frame ==`

These lines only give the frame rate and a lumped emulate time. For the phase breakdown, flash the
**measurement builds** (`single_prof`, `cpu_prof`, `ppu_prof` in `firmware/platformio.ini`, or
`PROFILE=1` on the Makefile targets). They are the same firmware plus `EMU_PROFILE`, which adds a
second line every 250 ms on every board, the PPU chip included:

```
PROF n=<frames> win=<ms> frame=<avg>/<max> vm=<avg>/<max> ... pushed=<n> bytes=<n> msgs=<n>
```

Each phase gives its mean per frame and its worst single frame in that window (µs); counters are
window totals. The phases (`firmware/src/profile.h`):

| Phase | Board | Meaning |
|---|---|---|
| `frame` | all | wall time of one frame, idle included |
| `vm` | single, cpu | guest instructions: emulate time minus syscalls |
| `sys` | single, cpu | all syscalls together; split into `submit` (`PPU_SUBMIT`), `dma` (`PPU_DMA`), `upload` (`PPU_UPLOAD`), `load` (`ASSET_LOAD`) |
| `compose` | single, ppu | the PPU composing the frame (inside `submit` on single, inside `recv` on ppu) |
| `wait` | cpu | blocked on READY before a send (the PPU chip still busy) |
| `wait` | ppu | waiting for the next message (the PPU chip idle) |
| `xfer` | cpu | SPI send: buffer prep + transmit |
| `recv`, `write` | ppu | executing a command stream (decode + compose); writing bulk bytes into PPU RAM |
| `convert`, `push` | single, ppu | RGB565 conversion; `tft.pushImage` |
| `cmp` | single | the changed-frame check that lets a static frame skip its push |
| `idle` | single, cpu | the frame-pacing delay |
| `print` | all | writing the previous `PROF` line (the UART TX is buffered, so this stays small) |

With `EMU_PROFILE` off, every timer compiles away and the firmware is the same code as the default
build. Comparing the frame rate and emulate time of a measurement-build run with a default-build run
of the same steps gives the timers' own overhead.

Each line averages one window of frames, so the ESP32 results are per-step averages, not per-frame
values; the `_max_us` columns keep the worst frame. Timing is noisy, so each configuration is measured
in several runs (5 by default) and reported as the per-step median with the min..max spread. Build
and flash everything from the tag worktree, not from the main working tree. A full run takes about
11 minutes.

Measurement conditions: power the PPU board before the CPU board (the CPU uploads graphics data once at
ROM boot), keep the inter-chip SPI at 40 MHz (`WIRE_CLOCK_HZ`; record it with the results if it was
lowered), and use the measurement builds.

### Single chip

1. Produce the ROM and pak (this also refreshes the pc_emu baseline) and copy them into the tag
   worktree's filesystem image:
   ```bash
   python bench/run_pc.py
   ```
   ```bash
   cp ../toy-compiler-v0.9/build/roms/bench.rom ../toy-compiler-v0.9/build/roms/bench.pak ../toy-compiler-v0.9/firmware/data/
   ```
2. From `../toy-compiler-v0.9`, flash the measurement build and upload the filesystem:
   ```bash
   mingw32-make flash PROFILE=1
   ```
   ```bash
   mingw32-make uploadfs PROFILE=1
   ```
3. Start capturing serial *before* launching the benchmark. `capture_serial.py` opens the port without
   resetting the board, writes `results/v0.9/logs/<time>_single.log`, and stops on Enter:
   ```bash
   mingw32-make bench-capture BOARDS=1
   ```
4. Pick **bench** in the boot menu. Wait for the `DONE` screen, then press Enter. Repeat 3–4 for each
   run.
5. Parse the runs together:
   ```bash
   python bench/parse_serial.py bench/results/v0.9/logs/*_single.log --config single
   ```
   This writes `bench/results/v0.9/esp32_single.csv` (medians, min, max) and `esp32_single_runs.csv`
   (every run).

### Two chips

Flash the measurement builds of both roles from the tag worktree (one board connected at a time, or
pass `UPLOAD_PORT=COMx`), and upload the filesystem to the `cpu` board:

```bash
mingw32-make flash-cpu PROFILE=1 UPLOAD_PORT=COMx
```
```bash
mingw32-make flash-ppu PROFILE=1 UPLOAD_PORT=COMy
```
```bash
cd ../toy-compiler-v0.9/firmware && pio run -e cpu_prof -t uploadfs --upload-port COMx
```

Capture **both** boards' serial at the same time, started before launching bench. With both boards
plugged in, one command records both and names each log after the board that wrote it:

```bash
mingw32-make bench-capture
```

Repeat for each run, then parse the runs of each board together:

```bash
python bench/parse_serial.py bench/results/v0.9/logs/*_cpu.log --config cpu
```
```bash
python bench/parse_serial.py bench/results/v0.9/logs/*_ppu.log --config ppu
```

These write `bench/results/v0.9/esp32_cpu.csv` and `esp32_ppu.csv` (plus the `_runs.csv` files). The inter-chip SPI clock
(`WIRE_CLOCK_HZ` in `firmware/src/wire.cpp`, 40 MHz by default) is part of the measurement
conditions: record it with the results if it was lowered.

### How the log is segmented

`parse_serial.py` looks for separator plateaus: runs of lines whose signal is at least `--sep-frac`
(default 0.8) × the plateau level. The signal is the emulate time for `FPS` lines, `vm` + `sys` for
the `PROF` lines of the single and cpu boards, and the per-frame wall time for the ppu board (it has
no emulator; separators run at ~18 fps there, slower than any measured step). It expects exactly one
plateau per step plus the final `DONE` separator. If it finds a different number, it stops and prints
the plateau positions, which usually means the capture started late or stopped early. The lines
between two consecutive plateaus belong to the step. The first and last line of each segment
straddle a transition, so they are dropped and the rest are averaged. Lines before the first plateau
(boot menu) and after the last one (halted CPU) are ignored. `FPS` and `PROF` lines are segmented
separately and joined per step.

Output columns, besides the per-phase `<phase>_us` (mean per frame) and `<phase>_max_us` (worst
frame):

| Column | Meaning |
|---|---|
| `fps_mean`, `emulate_us`, `convert_push_us` | from the `FPS` lines (single, cpu) |
| `prof_fps` | frames per second from the `PROF` windows (250 ms each) |
| `pushed_per_frame`, `bytes_per_frame`, `msgs_per_frame` | TFT pushes, wire bytes (padding included) and wire messages per frame |
| `decode_us` | command execution without compose: `submit − compose` (single), `recv − compose` (ppu) |
| `work_us` | single, cpu: `frame − idle`, the time the frame's work takes; the primary timing measure |
| `busy_us`, `busy_pct` | ppu only: `frame − wait`, and its share of the frame |
| `runs`, `<col>_min`, `<col>_max` | with several logs: number of runs, and each column's spread over them (the column itself is the median) |
| `unaccounted_us` | `frame` minus the phases that make it up: ~10–20 µs of loop overhead. On single chip, frames that push also copy the pushed frame for the next changed-frame check (~0.13 ms), which no phase covers. |
| `pc_instr_per_frame`, `mips_eff` | pc_emu's instructions/frame and instructions ÷ emulate-µs (whole-system throughput) |
| `mips_vm` | instructions ÷ `vm` µs: the VM's own throughput |

Check the parser without hardware:

```bash
python bench/test_parse_serial.py
```

The test simulates the firmware's averaging loops frame by frame (the `FPS` lines of single and cpu,
and the `PROF` lines of all three boards), using the pc_emu costs and a simple ESP32 timing model.
It then checks that every step is found, that the parsed times match the model within 5%, that the
phases add up to the frame, and that three runs aggregate to medians inside their min..max range.

## Figures

```bash
python bench/plot.py
```

Draws every figure from the result CSVs into `results/v0.9/figures/`, as PNG (300 dpi) and SVG, in the
SciencePlots style: instructions per frame against the 60 fps budget, the games' instruction mix,
single- against two-chip work time per step, the per-phase breakdown of each board, and the VM
throughput of each CPU kernel. With several runs the bars are medians and the error bars span the
runs. Figures whose CSV is missing are skipped.

### What the ESP32 numbers include

- **Single chip:** frame = VM + syscalls (command execution, compose, loads) + convert + changed-frame
  check + push + idle. The push is skipped when the frame's pixels did not change, so static steps
  (`IDLE`, `CPU_*`, loads, kernels, separators) have no push cost. With the cap lifted, `idle` is ~0.
- **Two chips:** the `cpu` board's frame = VM + syscalls (including `wait` for READY and `xfer` on
  the wire) + idle. The PPU chip receives, composes, converts and pushes every frame, unchanged or
  not, in parallel with the next frame's VM work. Its `wait` is the time it has nothing to do.
