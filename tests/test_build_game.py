#!/usr/bin/env python3
"""Tool test for tools/build_game.py: build a tiny game whose recipe uses every row kind (palette,
sprite, maps, song, raw, text, bake) and check the pack's table of contents, the generated ids
include, that the source compiles against it, and that --check reports a hand-edited include.
A recipe with a sprite row after another pack row must be refused. STDLIB only."""
import json
import os
import struct
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
TOOL = os.path.join(ROOT, "tools", "build_game.py")
sys.path.insert(0, HERE)
from test_png import make_indexed_png  # noqa: E402

GAME = "test_build_game"
PALETTE = [(i * 16, 255 - i * 16, i * 8) for i in range(16)]

MML = """\
speed 8
inst lead
  vol 15 12 9 | 9
ch0 lead o4 c4 e4
"""

SOURCE = f"""\
include "generated/{GAME}_assets.gen.txt";
include "generated/{GAME}_level.gen.txt";
{{
    int main() {{
        return PAL_PAL + ANIM_PLAYER_WALK_ID + ASSET_MAP_ROOM + ASSET_TUNE + ASSET_BLOB + ASSET_NOTE + SPAWN_SLIME + LV_MAP_W;
    }}
}}
"""

RECIPE = """\
# every row kind once
source   game/game.txt
palette  pal     art/pal.gpl
sprite   player  art/player.png  art/player.json  8
maps     maps    maps/legend.txt
song     tune    art/tune.mml
raw      blob    art/blob.dat
text     note    art/note.txt
bake     level   art/level.png   maps/legend.txt  LV
"""


def write(path, data, mode="w"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, mode) as f:
        f.write(data)


def make_project(d):
    write(os.path.join(d, "game", "game.txt"), SOURCE)
    write(os.path.join(d, "art", "pal.gpl"),
          "GIMP Palette\nName: test\n#\n" + "".join(f"{r} {g} {b} c{i}\n" for i, (r, g, b) in enumerate(PALETTE)))
    sheet = bytes(3 if c < 8 else 7 for _ in range(8) for c in range(16))     # two 8x8 frames
    write(os.path.join(d, "art", "player.png"), make_indexed_png(16, 8, sheet, PALETTE, 0), "wb")
    write(os.path.join(d, "art", "player.json"), json.dumps({
        "frames": [{"frame": {"x": 0, "y": 0, "w": 8, "h": 8}, "duration": 125},
                   {"frame": {"x": 8, "y": 0, "w": 8, "h": 8}, "duration": 125}],
        "meta": {"frameTags": [{"name": "walk", "from": 0, "to": 1}]}}))
    write(os.path.join(d, "art", "tune.mml"), MML)
    write(os.path.join(d, "art", "blob.dat"), bytes([1, 2, 3]), "wb")
    write(os.path.join(d, "art", "note.txt"), "hi")
    write(os.path.join(d, "art", "level.png"), make_indexed_png(2, 1, bytes([1, 0]), PALETTE, 0), "wb")
    write(os.path.join(d, "maps", "legend.txt"), "flags solid=0\n0 5\n1 6 solid\n")
    write(os.path.join(d, "maps", "room.png"), make_indexed_png(2, 2, bytes([0, 0, 0, 1]), PALETTE, 0), "wb")
    write(os.path.join(d, "maps", "room.map.txt"),
          "tileset  player_walk\npalette  pal\nbase     80\nentry    0  0 0  down\nspawn    slime  1 0\n")
    recipe = os.path.join(d, GAME + ".assets")
    write(recipe, RECIPE)
    return recipe


def tool(*args):
    return subprocess.run([sys.executable, TOOL, *args], capture_output=True, text=True, cwd=ROOT)


def main():
    ok = True

    def check(cond, msg):
        nonlocal ok
        print(("PASS " if cond else "FAIL ") + msg)
        ok = ok and cond

    with tempfile.TemporaryDirectory() as d:
        recipe = make_project(d)
        r = tool(recipe)
        if r.returncode != 0:
            print("build failed:\n", r.stdout, r.stderr)
            return 1

        # ---- the pack: six assets in recipe order ----
        pak = open(os.path.join(ROOT, "build", "roms", GAME + ".pak"), "rb").read()
        count = struct.unpack_from("<H", pak, 6)[0]
        check(pak[:4] == b"EPAK" and count == 6, "pack holds 6 assets")
        toc = [struct.unpack_from("<BBBBII", pak, 8 + 12 * i) for i in range(count)]
        check([t[0] for t in toc] == [4, 1, 2, 0, 0, 3],
              "types in recipe order: palette, sprite, tilemap, raw (song), raw, text")
        blob = [pak[t[4]:t[4] + t[5]] for t in toc]
        check(len(blob[0]) == 512 and len(blob[1]) == 8 * 8 * 2, "palette is 512 B, the clip is two 8x8 frames")
        check(blob[2][:2] == b"MP" and blob[2][6] == 1 and blob[2][7] == 0,
              "the map names its tileset (id 1) and palette (id 0) by the ids of the rows above it")
        check(blob[4] == bytes([1, 2, 3]), "raw asset is copied byte for byte")
        check(blob[5] == b"hi\x00", "text asset is NUL-terminated")

        # ---- the generated includes, next to the source ----
        gen = os.path.join(d, "game", "generated")
        ids = open(os.path.join(gen, GAME + "_assets.gen.txt")).read()
        for needle in ("const PAL_PAL = 0;", "const ANIM_PLAYER_WALK_ID = 1;", "const NUM_CLIPS = 2;",
                       "const ASSET_MAP_ROOM = 2;", "const ASSET_TUNE = 3;", "const ASSET_BLOB = 4;",
                       "const ASSET_NOTE = 5;", "const SPAWN_SLIME = 0;"):
            check(needle in ids, f"ids include has `{needle}`")
        level = open(os.path.join(gen, GAME + "_level.gen.txt")).read()
        check("const LV_MAP_W = 2;" in level and "LV_world[2]" in level, "bake row wrote the prefixed tilemap")
        check(os.path.isfile(os.path.join(ROOT, "build", "roms", GAME + ".rom")),
              "the source compiled against the generated includes")

        # ---- --check: clean right after a build, then reports an edited include ----
        r = tool("--check", recipe)
        check(r.returncode == 0 and "up to date" in r.stdout, "--check passes right after a build")
        with open(os.path.join(gen, GAME + "_assets.gen.txt"), "a") as f:
            f.write("// edited by hand\n")
        r = tool("--check", recipe)
        check(r.returncode == 1 and GAME + "_assets.gen.txt" in r.stdout,
              "--check names an include that no longer matches a fresh build")

        # ---- a sprite row after another pack row is refused ----
        bad = os.path.join(d, "bad_order.assets")
        write(bad, "source game/game.txt\nsong tune art/tune.mml\nsprite player art/player.png art/player.json 8\n")
        r = tool(bad)
        check(r.returncode != 0 and "come before" in r.stderr, "sprite rows after a song row are refused")

    print("ALL PASS" if ok else "SOME FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
