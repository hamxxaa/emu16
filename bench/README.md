# EMU16 benchmark v1

A measuring instrument for the frozen prototype (`v0.9-prototip`). It is a parameterized synthetic
load ROM plus host-side scripts. The ROM replays a fixed list of steps, and each step generates a
known amount of PPU traffic and CPU work per frame. The scripts measure what each step costs, under
`pc_emu` and on the ESP32. The benchmark changes nothing in the measured system: everything lives in
`bench/`, and the ROM is compiled and run from a separate checkout of the tag.

## Files

| File | Purpose |
|---|---|
| `schedule.json` | The step list (single source of truth): order, axis values, frame counts, separator burn. |
| `gen_schedule.py` | Validates `schedule.json` and writes `schedule.gen.txt` (const arrays `bench.txt` includes). |
| `schedule.gen.txt` | Generated; do not edit. |
| `bench.txt` | The benchmark ROM (EMU16 language). Bakes its own palette and generates its patterns at boot, so it needs no `.pak`. |
| `run_pc.py` | Builds and runs everything from the tag worktree under `pc_emu`, then writes `results/v0.9/pc_emu.csv`. |
| `parse_serial.py` | Splits a saved ESP32 serial log into steps, then writes `results/v0.9/esp32_<config>.csv`. |
| `test_parse_serial.py` | Self-test for `parse_serial.py` on synthetic logs (no hardware needed). |
| `results/v0.9/` | Baseline CSVs for `v0.9-prototip`. |

Everything is stdlib-only Python 3.

## What a run looks like

Steps run in schedule order. Each step has two parts:

1. **Separator** (`sep_frames` = 90 frames). The first frame restores the palette, clears the text
   plane and draws the step label (for example `05 SPR_64`). Every later frame runs a fixed CPU burn
   of `sep_burn` = 4000 loop iterations (96,145 instr/frame, under the core's 100k cap) and changes
   nothing on screen. A separator is the heaviest thing in the run but displays a static image, so
   it gives a unique signature in both serial formats: the highest emulate time, and (single chip)
   no TFT push.
2. **Measured part** (`step_frames` = 300 frames). Each frame emits, in this order: scroll
   (`SET_REG` ×2), a `TM_EDIT` of `tile` ids, a `PAL` of `pal` entries, a `TEXT` of `text` cells,
   `spr` bouncing sprites (OAM), `cpu` iterations of the burn loop, then `PRESENT`. An axis at 0
   emits nothing. Every emitted value changes each frame, so the screen changes every frame unless
   all PPU axes are 0.

After the last step, a final `DONE` separator runs, and then `main` returns the number of steps.
Under `pc_emu` that is `RESULT return=29`. On hardware the CPU halts and the DONE screen stays up.

The ROM reads no input and no clock, and its seeds are fixed. Every run executes the same instructions
and produces the same framebuffers on every host.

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

To change the schedule, edit `schedule.json` and rerun `run_pc.py` (it regenerates
`schedule.gen.txt`). Axis levels above 20 text cells must be multiples of 20, and above 32 tiles
must be multiples of 32, so that each axis maps onto one rectangular command.

## pc_emu measurements

```bash
python bench/run_pc.py
```

What it does:

1. Uses (or creates) a detached worktree of the tag at `../toy-compiler-v0.9`, and checks that its
   HEAD is the tag's commit and that its tracked files are unmodified.
2. Regenerates `schedule.gen.txt`, copies the `bench/` sources into `<worktree>/bench/`, and compiles
   with the worktree's `main.py`. That way `include "../lib/..."` resolves to the tag's libraries.
3. Builds `<worktree>/pc_emu.exe` with the tag's Makefile flags, if it is missing or `--rebuild` is
   passed.
4. Runs the whole ROM once. The run must halt with `return` equal to the number of steps.
5. Reruns the ROM to every step boundary (`--frames N`, in parallel) and differences the cumulative
   `instr` counts.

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
| `instr_first_frame`, `instr_last_frame` | the step's first / last frame. The first frame also copies the step parameters, which adds ~90 instructions. |
| `cmd_bytes` | PPU command bytes per measured frame |
| `pct_of_60fps_budget`, `over_60fps_budget` | against 31,666 instr/frame = the ~1.9 M instr/s ESP32 VM throughput in `experiments/REPORT.md` ÷ 60 |
| `split_frames` | whether a sampled frame hit the 100k batch cap |
| `checksum` | FNV-1a 64 of the framebuffer after the step's last frame |

Two consecutive runs produce byte-identical CSVs.

### Per-unit CPU cost (v0.9, from the baseline)

| Work | Cost |
|---|---|
| harness per frame (idle: `cmd_reset` + empty OAM + `PRESENT`) | 150 instr |
| one moving sprite (move + bounce + `oam_set` + OAM bytes) | ~325 instr |
| one tile id (`TM_EDIT`) | ~31 instr |
| one palette entry (`PAL`) | ~62 instr |
| one text cell (`TEXT`) | ~76 instr |
| scrolling (any speed) | 183 instr, constant |
| one `cpu` loop iteration | 24 instr |

These are the CPU-side costs of *building* the command stream through `lib/ppu.lib`. The PPU's own
compose time is not an instruction count. It appears only in the ESP32 emulate time (single chip) or
on the PPU chip (two chips).

## ESP32 measurements (on the hardware)

The firmware prints one rolling-average line about once per second, when `ENABLE_DEBUG_LOGS` is on
(it is on by default in v0.9):

- single chip: `== FPS n | emulate x, convert+push y (us/frame) ==`
- two-chip `cpu` board: `== FPS n | emulate x us/frame ==`

Each line averages roughly the last second of frames, so the ESP32 results are per-step averages,
not per-frame values. Build and flash everything from the tag worktree, not from the main working
tree.

### Single chip

1. Produce the ROM (this also refreshes the pc_emu baseline) and copy it into the tag worktree's
   filesystem image:
   ```bash
   python bench/run_pc.py
   ```
   ```bash
   cp ../toy-compiler-v0.9/build/roms/bench.rom ../toy-compiler-v0.9/firmware/data/
   ```
2. From `../toy-compiler-v0.9`, flash the default `single` env and upload the filesystem:
   ```bash
   mingw32-make flash
   ```
   ```bash
   mingw32-make uploadfs
   ```
3. Start capturing serial to a file *before* launching the benchmark. pyserial is not installed in the
   system Python, so use PlatformIO's monitor. The `log2file` filter writes
   `platformio-device-monitor-<date>.log` in the current directory:
   ```bash
   cd ../toy-compiler-v0.9/firmware && pio device monitor -b 115200 -f log2file
   ```
4. Pick **bench** in the boot menu. Wait for the `DONE` screen (about 5–6 minutes), then wait a few
   more seconds and stop the monitor (Ctrl+C).
5. Parse the log:
   ```bash
   python bench/parse_serial.py path/to/platformio-device-monitor-XXXX.log --config single
   ```
   This writes `bench/results/v0.9/esp32_single.csv`.

### Two chips (optional)

Flash the `cpu` and `ppu` envs from the tag worktree (one board connected at a time, or pass
`UPLOAD_PORT=COMx`), upload the filesystem to the `cpu` board, and capture the **cpu** board's serial:

```bash
mingw32-make flash-cpu UPLOAD_PORT=COMx
```
```bash
mingw32-make flash-ppu UPLOAD_PORT=COMy
```
```bash
cd ../toy-compiler-v0.9/firmware && pio run -e cpu -t uploadfs --upload-port COMx
```
```bash
cd ../toy-compiler-v0.9/firmware && pio device monitor -e cpu -b 115200 -p COMx -f log2file
```
```bash
python bench/parse_serial.py path/to/the.log --config cpu
```

This writes `bench/results/v0.9/esp32_cpu.csv`.

### How the log is segmented

`parse_serial.py` looks for separator plateaus: runs of lines whose emulate time is at least
`--sep-frac` (default 0.8) × the plateau level. It expects exactly one plateau per step plus the
final `DONE` separator. If it finds a different number, it stops and prints the plateau positions,
which usually means the capture started late or stopped early. The lines between two consecutive
plateaus belong to the step. The first and last line of each segment straddle a transition, so they
are dropped and the rest are averaged. Lines before the first plateau (boot menu) and after the last
one (halted CPU) are ignored.

If `results/v0.9/pc_emu.csv` exists, the output joins in each step's `pc_instr_per_frame` and an
effective throughput `mips_eff` = instructions ÷ emulate-µs (M instr/s). On a single chip the emulate
time includes the PPU compose. On the `cpu` board it includes waiting for the PPU chip, which always
composes and pushes. So `mips_eff` is a whole-system figure, not a pure VM figure.

Check the parser without hardware:

```bash
python bench/test_parse_serial.py
```

The test simulates the firmware's averaging loop frame by frame for both formats, using the pc_emu
costs and a simple ESP32 timing model. It then checks that every step is found and that its emulate
time matches the model within 5%.

### What the ESP32 numbers include

- **Single chip:** frame time ≈ emulate (VM + PPU command execution + compose) + convert (~0.8 ms)
  + push (~9.35 ms). The push is skipped when the frame's pixels did not change, so static steps
  (`IDLE`, `CPU_*`, separators) have no push cost.
- **Two chips:** the `cpu` board's emulate time includes waiting for the PPU chip to finish its
  previous compose+push. The PPU chip pushes every frame, so light steps all bottom out at that wait
  (~10–11 ms) and look alike there.
