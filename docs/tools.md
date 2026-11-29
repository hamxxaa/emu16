# Tools reference

Everything in `tools/` is Python, stdlib-only (`tools/png.py` is a hand-written indexed-PNG
reader and writer, so there is no Pillow dependency anywhere in the pipeline). These build the `.pak` from source
art; see [file-formats.md](file-formats.md) for what they produce and
[README → Making a game](../README.md#making-a-game) for the everyday workflow.

`build_game.py` is the one you run: it builds a whole game from its recipe. The other tools are the
steps it runs, each usable on its own.

## `build_game.py`

Builds a game's ROM, its asset pack and its generated includes from one recipe file.

```
python tools/build_game.py <game> [<game> ...] [--all] [--stage] [--check]
```

`<game>` is a name; its recipe is `assets/<game>/<game>.assets`, and everything the game is built
from lives in that folder. A path ending in `.assets` works too. `--all` builds every recipe under
`assets/`.

**Where everything is**

| What | Where |
|---|---|
| Recipe, palette, sprite sheets, maps, songs | `assets/<game>/` (hand-authored, tracked) |
| ROM and pack | `build/roms/<game>.rom`, `build/roms/<game>.pak` |
| Generated includes | `generated/` next to the game's source file (tracked) |
| Intermediate files | `build/games/<game>/` (rebuilt from scratch on every run) |
| What the handheld is flashed with | `firmware/data/<game>.rom`, `.pak` (written by `--stage`) |

**Recipe rows** (`#` starts a comment; every path is relative to the recipe file):

```
source   ../../examples/arena.txt                   # the game's source file (required, once)
palette  master  master.gpl                         # -> const PAL_MASTER
sprite   hero    sprites/hero.png  sprites/hero.json  10 [rot=90,180,270]
                                                    # -> const ANIM_HERO_<TAG>_ID + the clip tables
maps     maps    maps/legend.txt [sprite_slots]     # every <map>.png + <map>.map.txt in the folder
                                                    # -> const ASSET_MAP_<MAP>, const SPAWN_<TYPE>
song     theme   music/theme.mml                    # -> const ASSET_THEME
raw      table   data/table.bin                     # -> const ASSET_TABLE (bytes, as they are)
text     intro   data/intro.txt                     # -> const ASSET_INTRO (NUL-terminated)
bake     level   maps/level.png  maps/level_legend.txt [PREFIX]
                                                    # a tilemap compiled into the ROM, not packed
```

- **Pack ids follow row order.** `palette` and `sprite` rows come first, because a clip's id is its
  pack id; a recipe with a sprite row after a `maps`, `song`, `raw` or `text` row is refused.
- **One ids include.** Every id above is written to `generated/<game>_assets.gen.txt`; the game
  includes that one file and never writes a pack id by hand.
- **`bake` rows** each write `generated/<game>_<name>.gen.txt` (the arrays `pixel_map.py` produces,
  with the optional prefix).
- The row formats are those of the tool that does the work: `palette`/`sprite` are
  `image_import.py` rows, `maps` is a `map_set.py` folder, `song` is an `mml.py` source, `bake` is a
  `pixel_map.py` call.

**`--stage`** also copies the ROM and the pack into `firmware/data/`, where `make uploadfs` picks
them up.

**Make targets.** `make games` builds every shipped game (`GAMES` in the `Makefile`: arena,
block_blast, deeper) and the menu; `make stage` does the same with `--stage`, which is the one
command to run before `make uploadfs`.

**`--check`** changes nothing that is tracked. It builds under `build/` and compares the result with
the generated includes next to the source and with the copies in `firmware/data/`, lists every file
that is out of date, and exits 1 if there is one. The regression suite runs it on every recipe
(`tests/test_shipped_roms.py`), so a stale include or a stale staged ROM fails the tests.

A ROM with no assets needs no recipe: `python main.py examples/menu.txt --save-rom menu`.

## `image_import.py`

Imports LibreSprite/Aseprite indexed PNG + JSON exports into the asset pipeline.

```
python tools/image_import.py <project_list> <out_dir>
```

`<project_list>` is whitespace-separated lines, `<name> <src> <json|-> <fps_default|-> [rot=<angles>]`,
`#` for comments, with paths relative to the list file. (`build_game.py` writes this list from a recipe's
`palette` and `sprite` rows.)
- A row whose `json` field is `-` is the **master palette** source: `<src>` is either a `.gpl`
  (GIMP/LibreSprite palette, the editable source of truth) or an indexed PNG (its embedded PLTE is
  used). Its colors become a 512-byte RGB565 palette asset. **Line order = palette index order:
  append new colors, never reorder or insert**, or every sprite's baked-in color indices shift.
- Every other row is a sprite sheet PNG; each animation tag in its JSON (or the whole sheet, if
  untagged) becomes one concatenated sheet asset (all its frames back to back).
- An optional fifth field `rot=90,180,270` bakes those clockwise rotations of every frame as extra
  pattern slots after the base ones, since the PPU cannot rotate a pattern when it draws. 90 and 270
  need square frames. Rotation `n` (in the order listed) of frame `k` lands at
  `base_slot + (n+1)*count + k`. In a recipe it is the optional last field of a `sprite` row.

Emits into `<out_dir>`: one `.bin` blob per asset, `assets.manifest` (feeds `pack_assets.py`; asset
order = EPAK id order), and `sprites.gen.txt` (the `const` ids + clip-registry tables a game
`include`s; see [file-formats.md](file-formats.md#build-time-only-files-not-shipped-not-read-at-runtime)).

## `pack_assets.py`

Packs a manifest's worth of asset blobs into one `.pak` file.

```
python tools/pack_assets.py <manifest> <out_basepath>
```

Manifest lines: `<name> <type> <width> <height> <source>` (`#` comments), `type` one of
`raw|sprite|tilemap|text|palette`, with `source` relative to the manifest. Writes
`<out_basepath>.pak` (ships next to the `.rom`) and `<out_basepath>_assets.txt` (`const
ASSET_<NAME> = <id>;` per asset, for source that references assets by name rather than by
hand-tracked id). Full byte layout:
[file-formats.md](file-formats.md#2-pak-the-asset-pack-epak).

## `pixel_map.py`

Author **one** tilemap by painting it: an indexed PNG where each pixel is one 16×16 tile.

```
python tools/pixel_map.py <map.png> <legend.txt> <out.gen.txt> [--name PREFIX]
```

The PNG's width/height are the world's tile dimensions. Each pixel's palette index is looked up in
the legend to get a PPU pattern slot id and that tile's flags:

```
flags solid=0 dig=2 hazard=3 ore=4   # declare the flag bits once; their meaning is the game's
0 1 solid dig                        # palette index 0 -> tile 1, solid and diggable
3 3                                  # index 3 -> tile 3, no flags
5 8 solid hazard
```

The tool only ORs the named bits into each tile's flag byte; what a bit means is decided by the code
(`map.lib` and `platform.lib` read bit 0 as solid). Decorations are just tiles too: the tool has no separate object layer. Place actual
game objects (player, enemies, NPCs) with ordinary code, not painted pixels. Output is a
brace-wrapped compilation unit: `const MAP_W`/`MAP_H`, `var byte world[MAP_W*MAP_H]` (tile id per
cell, row-major, which doubles as the CPU collision map), `var byte tile_flags[N]` (property byte per
tile id, from the legend). This is the **bake-into-the-ROM** path; for a game with multiple maps
loaded from the `.pak` at runtime, use `map_set.py` instead.

## `map_set.py`

Builds a **set** of pak-loadable maps from a folder of painted PNGs + text descriptors: the
multi-map counterpart to `pixel_map.py` (reuses its legend/world/flags parsing internally).

```
python tools/map_set.py <maps_dir> <legend.txt> <out_dir> \
    [--name GAME] [--sprite-slots 80] [--assets <preceding_manifest>]
```

Every `*.png` in `<maps_dir>` must have a matching `<name>.map.txt` descriptor (same basename); the
tool globs the whole directory, so an orphaned PNG without a descriptor is a hard error, not a silent
skip (don't drop stray PNGs into a maps folder). All maps share **one legend**, validated so every
map's PNG only uses palette
indices the legend defines. This is what catches "tile 17 = water in forest, lava in cave" before it
becomes a silent, gameplay-breaking bug.

**Descriptor (`<name>.map.txt`) directives:**
```
tileset  forest_tiles      # pak asset NAME the tileset DMAs from (omit -> keep current)
palette  master            # pak asset NAME the palette DMAs from (omit -> keep current)
base     80                # PPU pattern slot the tileset loads at; MUST be >= --sprite-slots
entry    0  6 40  down     # entry id, tile x, tile y, facing (side|up|down) -- id 0 = new-game default
entry    1  30 2  down     # a second entry point, e.g. arrival through a door
spawn    slime  12 8       # type-name, tile x, tile y, [arg]  (no 'player' type -- entries place it)
warp     30 24  cave  0    # trigger tile x,y -> map name 'cave', arrive at ITS entry 0, [arg]
```

**`--assets <manifest>`**: a map's `tileset`/`palette` usually name an *ordinary* pak asset (a
sprite sheet/palette from `image_import.py`'s output), not another map, and this tool only sees the
maps folder, so it cannot know that asset's real pak id (its line position in the game's *full*
manifest) on its own. Pass `--assets` pointing at the manifest for everything that will be packed
**before** the maps (it only needs to list names in the right order; their source files need not
exist yet). The tool then resolves every `tileset NAME`/`palette NAME` against that manifest and
numbers its own maps starting right after it. `maps.manifest` (its own output) is meant to be
concatenated directly onto the end of that preceding manifest before packing. Without `--assets`,
maps are assumed to be the only/first things in the final pack (ids start at 0). An unresolvable
name is a **hard error** (not a silent fallback to "keep current"): a map that explicitly asked for
a tileset failing quietly would be far worse than failing loudly at build time.

**Outputs** (in `<out_dir>`): `<name>.map` (one headered binary blob per map; full byte layout:
[file-formats.md](file-formats.md#3-map-blobs-a-tilemap-asset)), `maps.manifest` (a
`pack_assets.py` manifest fragment, one `tilemap` line per map), `maps.gen.txt` (`const
SPAWN_<NAME> = <id>;` for every spawn type name seen, first-use order).

Caps (validated, not just documented): 96×96 max tile dimensions, 48 spawns / 16 warps / 16 entries
per map.

## `mml.py`

Compiles a song written in **MML** (Music Macro Language: music as text) into a packed `.song` blob.

```
python tools/mml.py <in.mml> <out.song>
```

The blob is loaded at runtime by `music_load_song()` (pack it as a `raw` asset with `pack_assets.py`).
It is **self-contained** (it carries its own instrument definitions), so different songs can use
completely different sounds; that is what makes runtime track-swapping (overworld theme vs fight theme)
one call with a different pak id.

MML in brief: directives `speed N` / `groove A B C` (the tempo / swing table); `inst NAME` blocks with
`vol`/`duty`/`arp` macros (`|` marks the loop point), `vib DEPTH SPD DELAY`, `noise M`; `drum LETTER
INST NOTE` one-letter drum shortcuts; and per-channel tracks `chN NAME <notes>`. Notes are `a`–`g`
(`+`/`#` sharp, `-` flat), `r` rest, octave `o4`/`>`/`<`, lengths `c4`/`c8.`/`c12` (triplet), default
length `l`, `@inst` to switch, `[ … ]N` to repeat. The **row-grid resolution is chosen automatically**
(the LCM of the note lengths used) so triplets and straight notes coexist with the fewest rows; one
pattern, ≤255 rows. Output byte layout: [file-formats.md](file-formats.md#4-song-blobs-song). A
game's songs live in its asset folder (`assets/<game>/music/`) and reach the pack through a `song`
row in its recipe; `assets/music/` holds the standalone ones. Start with `showcase.mml`, a
heavily-commented reference file that demonstrates every feature above. `examples/block_blast.txt`
is the real in-game consumer (pak-loaded song + SFX over it).

**Fast preview (no ROM):** `python tools/mml.py song.mml --preview` compiles the song and **plays it**
straight away, with no ROM, no pak and no EMU16 compile. It renders through `song_render` (a tiny native tool
that links the real `emulator/apu.cpp`, so the preview is byte-identical to the game's audio; build it
with `make song_render`). Also: `--wav out.wav` writes the audio instead of playing, `--seconds N` /
`--loops N` set the length. This is the write→hear loop for composing.

## `png.py`

Not run directly. A minimal stdlib-only indexed-PNG (PLTE-mode) reader/writer used internally by
`image_import.py`, `pixel_map.py`, and `map_set.py`.
