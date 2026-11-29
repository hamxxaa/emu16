# Libraries reference

`lib/*.lib` files are plain EMU16 source, `include`d exactly like any other file, with no special
library format or build step. This is the full function-by-function reference; for the practical
"what do I include to make a game" tour, see the [README](../README.md#making-a-game).

Each library has one job:

| Library | Job |
|---|---|
| [`io.lib`](#iolib-cpu-side-io) | Generic memory peek/poke, input reading, buttons. Nothing PPU-shaped. |
| [`sys.lib`](#syslib-host-syscall-wrappers) | Every host syscall wrapper. Only syscalls. |
| [`ppu.lib`](#ppulib-the-graphics-interface) | Builds the PPU command stream: scroll, sprites, text plane, palette, font. |
| [`map.lib`](#maplib-pak-loaded-maps) | Loads a pak map blob, reads its spawns/warps/entries, answers tile-collision queries. |
| [`scene.lib`](#scenelib-camera--sprite-cast) | Reflects the resident world onto the screen: camera + streaming + Y-sorted cast. Nothing else. |
| [`game.lib`](#gamelib-small-gameplay-helpers) | PRNG + AABB collision. |
| [`anim.lib`](#animlib-sprite-animation) | Per-entity animation clips: which pattern slot to draw this frame. |
| [`platform.lib`](#platformlib-side-view-physics) | Side-view gravity, walking, jumping and block-and-slide against a tile grid. |
| [`event.lib`](#eventlib-the-eventstate-spine) | 256 save-backed flags. |
| [`apu.lib`](#apulib-the-sound-chip-interface) | Builds the APU command stream: instruments, notes, volume. |
| [`music.lib`](#musiclib-song-sequencer--sfx-arbiter) | Plays pak-loaded songs and lets sound effects borrow a voice. |

Include order matters for two reasons: (1) the compiler dedups `include` **by file path**, so
including the same library from two different files is safe (no duplicate-symbol error) as long as
it's literally the same path; (2) a few libraries expect to be included *after* something else that
defines constants they read (noted per library below). The wrong order gives an
"undefined identifier" at compile time, not a subtle runtime bug.

## `io.lib`: CPU-side I/O

No PPU knowledge, no drawing, no font data: just generic memory access, input and button state.
Every routine is a NAKED asm function: no prologue/epilogue, the asm body supplies its own `RET`.
Calling convention (matches the compiler): arg1→R1, arg2→R2, arg3→R3, return value→R0.

- `poke_byte(addr, val)` / `peek_byte(addr)`: raw single-byte memory access.
- `poke(addr, val)` / `peek(addr)`: raw little-endian word access.
- `read_input()`: the raw button bitmask at `INPUT` (`0xFFFF`).
- `BTN_LEFT` `BTN_UP` `BTN_RIGHT` `BTN_DOWN` `BTN_A` `BTN_B` `BTN_X` `BTN_Y`: `const` bit masks for
  `read_input()`/`button()`.
- `button(mask)`: true if the given button is currently held.
- `buttons_update()`: snapshots the current button state into `btn_prev` for next frame's edge
  detection. **Call exactly once per frame**, after that frame's `button_pressed`/`button_released`
  checks (they compare against the *previous* frame's snapshot; updating first would erase the
  edge before you can see it).
- `button_pressed(mask)` / `button_released(mask)`: edge detection: true only on the frame the
  button transitions (press / release respectively). Requires `buttons_update()` once per frame to
  be meaningful.

## `sys.lib`: host syscall wrappers

Every real host syscall, wrapper-per-number, and nothing else. Thin naked-`asm` bodies around
syscalls 1-17; see [syscalls.md](syscalls.md#reference) for full semantics of each.
`sys_list_roms` `sys_get_rom_name` `sys_load_rom` `sys_reset` `sys_present` `sys_time` `sys_save`
`sys_load` `sys_save_exists` `sys_asset_info` `sys_asset_load` `sys_set_fps` `sys_ppu_submit`
`sys_ppu_dma` `sys_ppu_upload` `sys_apu_submit` `sys_apu_ticks`.

**Deliberate exception:** syscall `0x7F` (ECHO, a PC-only test diagnostic; see
[syscalls.md](syscalls.md#notes--per-host-differences)) has **no wrapper here**. No shipped game
should ever call it, so it doesn't belong in the file every real game includes; the one test that
needs it (`tests/test_syscall_echo.txt`) carries its own tiny local wrapper instead, using the exact
same naked-asm pattern as everything else in this file.

## `ppu.lib`: the graphics interface

The CPU-side command-buffer builder for the PPU, plus the font it uploads (only the PPU consumes the font, so it
lives here). Includes `sys.lib` for the three `sys_ppu_*` wrappers it calls internally. See
[Architecture → PPU](architecture.md#ppu) for the wire format and the "PPU never touches CPU memory"
invariant.

**Not here:** CPU-side tile collision and pak-loaded maps (see [`map.lib`](#maplib--pak-loaded-maps));
camera/streaming and the sprite cast (see [`scene.lib`](#scenelib--camera--sprite-cast)).

**Frame shape:**
```c
cmd_reset();
// ... build commands: ppu_backdrop / ppu_scroll / oam_set / tile_text ... ...
ppu_present();   // appends OAM + PRESENT, flushes to the PPU (compose + display + pace)
```

**Font:** `var byte font8x8[768]`, the baked-in 8×8 bitmap font (ASCII 32-127). Lives in the ROM's
DATA section (loads with the ROM on every host, no separate load, no load-order dependency) and is
consumed **only** through `ppu_upload_font`, below.

**Region/sentinel constants:** `PPU_PAT` `PPU_FONT` `PPU_TILEMAP` `PPU_PAL` (flat PPU-RAM addresses,
must match `emulator/ppu.cpp`; see [memory-map.md](memory-map.md#ppu-graphics-ram)); `GLYPH_SOLID`
(96, a full 8×8 block for dialog-box fills); `GLYPH_BLANK` (97, an all-zero glyph distinct from slot
0's "skip this cell" sentinel, so a space character can still get an opaque background);
`PPU_NO_BG` (255, the TEXT command's "transparent background" sentinel).

**Command buffer:**
- `cmd_reset()`: start a fresh frame (empties the command buffer and the OAM shadow, via `oam_clear()`).
- `cu8(v)` / `cu16(v)`: append one byte / one little-endian word (low-level; most callers use the
  higher-level functions below instead).
- `ppu_backdrop(rgb565)`: set palette entry 0 (shows wherever nothing else draws).
- `ppu_scroll(x, y)`: set background scroll (window-relative 0-511, wraps as a torus). Call every
  frame before `ppu_present` to move the camera.

**Sprites (OAM shadow)**: build during frame logic, `ppu_present` emits it as one OAM command.
`(x,y)` is **screen-space** (do world→screen conversion yourself, or use `scene.lib`'s `scene_draw`).
`attr`: bit0 flipx, bit1 flipy, bit2 behind-background. Emit back-to-front (smallest feet-Y first)
for correct Y-sort.
- `oam_clear()`: empty the sprite list (also done by `cmd_reset`; call directly mid-frame to
  rebuild only OAM).
- `oam_set(pat, x, y, attr)`: add a 16×16 sprite.
- `ppu_emit_oam()`: append the OAM command for the current shadow list (exposed so tests can inspect
  the bytes without presenting, which would yield the frame).
- `ppu_present()`: emit OAM + PRESENT and submit. **The** end-of-frame call.

**Text plane** (20×16 cells, `{glyph, fg, bg}` each, the whole screen): `glyph = ascii - 32`
(space = 0 = empty cell, *skipped entirely* by the compositor, not just blank).
- `tile_text(cx, cy, s, color)`: draw a NUL-terminated string, transparent background (HUD over the
  world). Clips to the 20-cell row width; it does **not** wrap to the next row.
- `tile_text_bg(cx, cy, s, fg, bg)`: same, but "off" pixels also paint `bg` (opaque cell); use it for
  dialog/menu text so letters don't show the tilemap through the gaps between strokes. A space in the
  string is substituted with `GLYPH_BLANK` so the background fill still applies to it.
- `tile_fill(cx, cy, w, h, glyph, color)`: fill a block of cells with one glyph/color (a dialog box
  body = `GLYPH_SOLID`; erase = glyph 0).
- `tile_clear(cx, cy, w, h)`: shorthand for `tile_fill(..., 0, 0)`.
- `tile_number(cx, cy, n, color)`: draw a signed decimal integer (HUD scores/counters).
- **No bounds-clamping**: a string longer than the remaining columns on its row is **not** truncated
  by these functions: it spills into the next row's cells (or past `PPU_TEXTMAP` into OAM, for a
  long enough string on the last row). Callers with untrusted-length strings (e.g. `examples/menu.txt`
  displaying ROM filenames) must truncate themselves before calling.

**Palette (live effects):**
- `ppu_pal1(idx, rgb565)`: rewrite one palette entry; shows next `PRESENT`, no recompose needed.
  Flash/fade/cycle by editing entries per-frame; restore by re-DMAing the palette blob.
- `ppu_upload_font(src)`: upload the 8×8 font: `src` is a 768-byte ASCII 32-127 bitmap (`font8x8`,
  above) to slots 0-95, plus `GLYPH_SOLID`/`GLYPH_BLANK` synthesized at slots 96/97. Call once at
  startup; the PPU has **no default font**.

**Internal only** (used by the functions above, not meant to be called directly, but not
mechanically private; EMU16 has no visibility modifiers):
- `ppu_rdbyte(addr)`: reads one byte of guest memory. Duplicates `io.lib`'s `peek_byte` on purpose,
  so `ppu.lib` has no dependency on `io.lib`.
- `ppu_strlen(s)`: NUL-terminated string length, used by `tile_text_bg`.

## `map.lib`: pak-loaded maps

Parses a headered map blob from the `.pak` into the resident world, exposes its spawns/warps/entry
points, and answers CPU-side tile-collision queries against whatever world is currently resident,
whether that world came from `map_load()` or was baked into the ROM at compile time by
`tools/pixel_map.py`. Includes `ppu.lib` (for `PPU_PAT`/`PPU_TILEMAP`/`PPU_PAL` and `ppu_rdbyte`) and
`sys.lib` (for `sys_asset_load`/`sys_ppu_dma`/`sys_ppu_upload`). Blob format:
[file-formats.md](file-formats.md#3-map-blobs-a-tilemap-asset).

- `const PPU_SPRITE_SLOTS = 80`: the split point between boot-resident sprite patterns (0-79) and
  the per-map tileset region (80-127). Retune by changing this one constant.
- `const MAX_MAP_BLOB = 9728`: compile-time ceiling for the largest map this game can load (a 96×96
  world plus worst-case header/flags/entries/spawns/warps sections).
- `var byte map_buf[MAX_MAP_BLOB]`: the whole loaded blob; every `cur_*` global below is a pointer
  **into** this buffer, valid only until the next `map_load()`.

#### Map loading

- `int map_load(pak_id)`: load map `pak_id` from the `.pak`: parse the header, DMA its
  tileset+palette (skipped per-field if the header says 255 = keep current), set the section
  pointers, and push tiles: one bulk upload if the map fits the 32×32 PPU window, else it sets
  `cur_stream=1` so the frame loop should call `scene_stream()` instead of a one-time upload. Returns
  1 on success, 0 on a bad id, bad magic, or a blob too large for `map_buf`. Loading a new map simply
  overwrites `map_buf` and every `cur_*` pointer; there is no separate "unload" step.
- `cur_w`, `cur_h`: the loaded map's tile dimensions.
- `cur_world`, `cur_flags`: pass directly to `map_solid_at`/`scene_stream` as `cmap`/`flags`/`world`.
- `map_spawn_count()`, `map_spawn_field(i, f)`: `f`: 0=type 1=tx 2=ty 3=arg.
- `map_warp_count()`, `map_warp_field(i, f)`: `f`: 0=tx 1=ty 2=target_map_id 3=target_entry 4=arg.
- `map_entry_field(e, f)`: `f`: 0=tx 1=ty 2=facing (0=side 1=up 2=down).
- `map_warp_at(ptx, pty)`: index of the warp whose trigger tile is `(ptx,pty)`, or `-1` if none.
  The game-side pattern (see `examples/arena.txt`) is: on movement, check `map_warp_at` at the
  player's new tile; if found, look up its fields and call `map_load(target_map_id)` +
  place the player at `target_entry`.

**Tile collision** (CPU-side and the source of truth; the PPU never sees it):
- `map_solid_at(cmap, map_w, flags, wx, wy)`: nonzero if the tile under world pixel `(wx,wy)` is
  solid. `cmap` is a byte-per-tile grid, `flags` is a property table indexed by tile id (bit 0 =
  solid). Works against either `cur_world`/`cur_flags` (pak-loaded) or a compile-time-baked
  `world[]`/`tile_flags[]` (`tools/pixel_map.py`); it only needs the two byte arrays, not the
  map system itself. Caller keeps `(wx,wy)` in-bounds.

## `scene.lib`: camera + sprite cast

Reflects the CPU-resident world onto the screen. Nothing else: it does not parse maps, load assets,
or know whether the world it's streaming was pak-loaded or compiled in; `scene_stream` just takes a
`(world, map_w, map_h)` triple. Includes `ppu.lib` (for `cu8`, `oam_set`, `ppu_scroll`).

**Typical frame:**
```c
scene_follow(hero_x, hero_y, MAP_W, MAP_H);   // clamp camera to the world
cmd_reset();
scene_stream(&world, MAP_W, MAP_H);            // scroll + push the visible tiles
scene_clear();
scene_obj(hero_pat, hero_x, hero_y, hero_attr);
scene_obj(TREE_PAT, tree_x, tree_y, 0);        // ... more objects
scene_draw();                                  // Y-sort -> OAM
ppu_present();
```

**Camera & streaming:**
- `scene_follow(wx, wy, map_w, map_h)`: center the camera on world pixel `(wx,wy)`, clamped to a
  `map_w × map_h` tile world (16px/tile). A world smaller than the screen pins the camera at 0.
- `scene_stream(world, map_w, map_h)`: push the visible window of `world` into the PPU's 32×32
  tilemap torus and set the scroll registers. Emits one 1-cell `TM_EDIT` per visible tile (~99/frame),
  which is correct for any world size and wrap position. (Pushing only the newly revealed strip when
  the camera crosses a tile boundary would send less; it is not done.)

**Sprite cast (world-space, Y-sorted):**
- `scene_clear()`: empty the cast for this frame.
- `scene_obj(pat, wx, wy, attr)`: add an object at world coordinates.
- `scene_draw()`: insertion-sorts the cast by world Y, then emits back-to-front as OAM (nearer/lower
  objects draw on top), converting world→screen with the current camera.

## `game.lib`: small gameplay helpers

Includes `sys.lib` (for `sys_time`, used by `srand_time`). Including `sys.lib` yourself in the same
program is safe; the compiler dedups by path.

- `srand(seed)`: seed the PRNG (0 is remapped, since xorshift can't start at 0).
- `srand_time()`: seed from `sys_time()`, so each run differs. Call once at startup.
- `rand()`: 16-bit xorshift, next pseudo-random value (full range, may be negative).
- `rand_range(n)`: pseudo-random int in `[0, n)` for `n > 0`.
- `aabb(ax, ay, aw, ah, bx, by, bw, bh)`: 1 if box A overlaps box B, else 0. Integer AABB overlap,
  used for hit detection and simple physics.

## `anim.lib`: sprite animation

Per-entity animation clips for PPU sprites. A **clip** is a run of consecutive pattern slots
(`base`, `base+1`, ..., `base+count-1`), one per frame. The library does not draw: it returns the
pattern slot to hand to `oam_set` (or `scene_obj`). Timing divides the elapsed milliseconds by the
frame period, so the frame rate only changes how finely the timeline is sampled, never the animation
speed. Includes `sys.lib` (`sys_time`).

- `const ANIM_MAX = 16`: entity slots.
- `anim_play(i, base, count, period)`: run a clip on entity `i` at `period` ms per frame. Timing
  restarts only when the clip changes, so holding the same clip keeps its phase. `period` usually
  comes from `clip_period[asset_id]` (written by `image_import.py` from the LibreSprite frame times).
- `anim_pat(i)`: the pattern slot to draw now.
- `anim_restart(i)`: back to frame 0 (re-trigger a one-shot, or call while idle to hold frame 0).
- `anim_elapsed(i)`: milliseconds into the current clip, to time an event to a frame.
- `anim_base_pat(i)`: the clip's frame-0 slot. `anim_clear(i)`: drop the clip.

## `platform.lib`: side-view physics

Gravity, walking, jumping and axis-separated block-and-slide for one entity in a side view. It reads
the same byte grid the renderer draws (`world[]` of tile ids) through a `flags[]` table (bit 0 =
solid), so a runtime tile edit changes physics and pixels together. It needs only that grid, not
`map.lib`, so the world may be baked into the ROM or pak-loaded. Positions are integer world pixels;
velocity is 8.8 fixed point with a per-axis remainder, applied one pixel at a time, so a fast fall
cannot tunnel through a tile. The world must have a solid border ring. Includes `ppu.lib`
(`ppu_rdbyte`).

- `plat_bind(&world, map_w, map_h, &flags)`: once. `plat_spawn(x, y)`: place the body.
- `plat_update(input_x, jump_pressed)`: one step; `input_x` in {-1, 0, 1}, `jump_pressed` 1 only on
  the frame the button goes down.
- State: `plat_x`, `plat_y` (top-left), `plat_vx`, `plat_vy`, `plat_grounded`, `plat_facing` (-1 or
  +1), `plat_impact` (the downward speed on the frame it landed, else 0).
- Tunables (globals, overwrite after the include): `plat_gravity`, `plat_terminal`, `plat_walk`,
  `plat_jump`, and the body box inside the 16×16 sprite, `plat_box_l/r/t/b`.
- Queries: `plat_solid_px(wx, wy)`, `plat_flag_at(wx, wy, mask)` (any `mask` bits of the tile's
  flags, for game-defined properties such as hazards), `plat_blocked(px, py)`, `plat_on_ground()`.

## `event.lib`: the event/state spine

256 one-bit, save-backed flags: the gate for one-time triggers, gated doors, branching dialog, and
saved progress. Events themselves are ordinary game functions dispatched by a `switch` on an id (an
O(1) jump table; see the [README](../README.md#making-a-game)); this library only manages the flags.
A dialog box on the PPU model is just a text-plane rectangle (`tile_fill` + `tile_text_bg` from
`ppu.lib`) drawn directly by the game; there is no separate dialog-widget API.

- `const NUM_FLAGS = 256`, `const FLAG_BYTES = 32`.
- `flag_get(n)` / `flag_set(n)` / `flag_clear(n)`: bit `n` of the flag set.
- `flags_reset()`: zero every flag (new game).
- `flags_save(slot)` / `flags_load(slot)`: persist/restore the whole 32-byte flag blob via
  `sys_save`/`sys_load`. This is the simplest possible save format, with no header and no versioning; a game
  that saves more than flags wraps its own struct around this (or writes a separate blob to a
  different slot).

## `apu.lib`: the sound-chip interface

The CPU-side command builder for the **APU** (the audio unit, the PPU's twin; see
[architecture.md](architecture.md)). The APU has 4 voices (0,1 = pulse, 2 = triangle, 3 = noise);
you build a small command batch and flush it. Unlike the PPU there is **no present/latch**: commands
apply the instant `apu_submit()` returns.

- `au_reset()` / `au8(v)` / `au16(v)` / `apu_submit()`: start a batch, append bytes, flush it.
- **Raw voices** (fixed pitch + volume, for SFX/sweeps): `note_on(chan, freq, vol)` (freq in Hz),
  `note_off(chan)`, `set_vol(chan, vol)`, `set_duty(chan, duty)`.
- **Instruments** (the expressive path): define per-frame **macro tables** once, then trigger notes
  that reference them. `apu_inst_vol(id, loop, &table, len)` (levels 0–15, the loudness shape),
  `apu_inst_duty(id, loop, &table, len)` (0–3, pulse timbre), `apu_inst_arp(id, loop, &table, len)`
  (signed semitone offsets: one-channel chords and blips), `apu_inst_vibrato(id, depth, speed, delay)`,
  `apu_inst_noise(id, mode)` (0 = hiss, 1 = metallic). `loop` = the macro index to jump to at the end,
  or `255` = hold the last value.
- `note_on_inst(chan, note, inst)`: play MIDI `note` (60 = middle C, 69 = A4) with instrument `inst`;
  volume comes from the instrument's envelope. `note_slide(chan, note, rate)`: portamento glide.
- `apu_master_vol(v)`: overall output multiplier, `0`-`255` (`128` = unity, the default). One knob
  for "everything's too loud" rather than re-tuning every instrument's volume macro; persists across
  `music_load_song` calls (it isn't part of a song's state).
- `N_C4`, `N_A4`, …: MIDI note-number consts (add 12 per octave). `AN_*` are the Hz consts for the
  raw path.

You rarely call this directly for music; `music.lib` (below) drives it. Full conceptual walkthrough:
the raw music format is documented in [file-formats.md](file-formats.md#4-song-blobs-song).
Regression coverage: `tests/test_apu_cmdstream.txt` builds one batch through every encoder above and
checksums the exact bytes emitted (the command-stream analogue of `test_ppu_backdrop.txt`).

## `music.lib`: song sequencer + SFX arbiter

The CPU-side music driver: it walks a song and drives `apu.lib`, and lets sound effects borrow a
voice from the music. Call `music_frame()` **once per frame**; it owns that frame's APU batch.

All timing here is measured in **ticks**: the APU's 60 Hz frame tick (one game frame at 60 fps),
the same clock its instrument envelopes run on ([`sys_apu_ticks`](syscalls.md)). Because that tick is
counted from rendered audio rather than the game loop, song tempo and effect lengths track real time
at any frame rate: `music_frame()` reads how many ticks actually elapsed and advances by that many.

- `music_play(&order, &patterns, rows, speed)`: play a baked song. `order` = pattern indices
  (255-terminated, loops); `patterns` = cells of `[note, inst]` (`(((p*rows)+row)*4 + ch)*2`; note
  0 = hold, 1 = off, ≥2 = MIDI); `speed` = ticks per row.
- `music_play_groove(&order, &patterns, rows, order_loop, &groove, groove_len)`: same, but with a
  **groove table**: a byte array of per-row tick counts cycled one per row (a 2-entry `{7,5}` =
  swing; longer tables fine-tune tempo). `order_loop` = where the order list restarts.
- `music_load_song(pak_id, &buf, maxlen)`: **load a packed song from the `.pak`** into `buf`, upload
  its instruments, and play. Self-contained: different songs carry different instruments, so swapping
  a track (map theme ↔ fight theme) is one call with a different `pak_id`. Returns bytes loaded (0 =
  fail). Songs are authored in MML and compiled by [`tools/mml.py`](tools.md#mmlpy).
- `music_stop()`.
- `sfx_play(chan, note, inst, dur, prio)`: fire a sound effect: it steals `chan` for `dur` ticks at
  priority `prio` (the music on that channel "ducks"), then the interrupted music note resumes.

Regression coverage: `tests/test_music_sequencer.txt` drives a hand-baked 2-row song through
`music_play_groove`/`music_frame` and checks, bit by bit, that row/order advance, groove-table
cycling, the order-list loop point, and the full SFX steal-then-resume lifecycle (including that the
lock is per-channel, not global) all land correctly.
