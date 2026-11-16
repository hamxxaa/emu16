#!/usr/bin/env python3
"""Build a game's ROM and asset pack from its recipe (stdlib only).

Usage:
    python tools/build_game.py <game|recipe.assets> [...] [--all] [--stage] [--check]

    <game>     a game name: its recipe is assets/<game>/<game>.assets
    --all      every recipe under assets/
    --stage    also copy the ROM and the pack into firmware/data/ (what `make uploadfs` flashes)
    --check    change nothing that is tracked: build under build/ and compare the result with the
               generated includes next to the source and with the copies in firmware/data/.
               Lists every file that is out of date and exits 1 if there is one.

RECIPE  (<game>.assets: one row per line, whitespace-separated, '#' starts a comment; every path is
relative to the recipe file)

    source  <game.txt>                                the game's source file (required, once)
    palette <name> <file.gpl|.png>                    -> const PAL_<NAME>
    sprite  <name> <sheet.png> <sheet.json> <fps> [rot=90,180,270]
                                                      -> const ANIM_<NAME>[_<TAG>]_ID + the clip tables
    maps    <folder> <legend.txt> [sprite_slots]      every <map>.png + <map>.map.txt in the folder
                                                      -> const ASSET_MAP_<MAP>, const SPAWN_<TYPE>
    song    <name> <file.mml>                         -> const ASSET_<NAME>
    raw     <name> <file>                             -> const ASSET_<NAME>   (bytes, as they are)
    text    <name> <file>                             -> const ASSET_<NAME>   (NUL-terminated)
    bake    <name> <map.png> <legend.txt> [PREFIX]    a tilemap compiled into the ROM, not packed

Pack ids follow row order. `palette` and `sprite` rows come first, because a clip's id is its pack id.
The row formats are those of the tools that do the work: image_import.py (palette, sprite),
map_set.py (maps), mml.py (song), pixel_map.py (bake), pack_assets.py (the pack itself).

OUTPUT
    build/roms/<game>.rom                              the compiled game
    build/roms/<game>.pak                              its asset pack (no pack rows -> no pack)
    <source folder>/generated/<game>_assets.gen.txt    every id above, in one include
    <source folder>/generated/<game>_<name>.gen.txt    one per `bake` row
    build/games/<game>/                                intermediate files, rebuilt on every run
"""
import argparse
import glob
import os
import re
import shutil
import subprocess
import sys

TOOLS = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(TOOLS)
ROM_DIR = os.path.join(ROOT, "build", "roms")
STAGE_DIR = os.path.join(ROOT, "firmware", "data")
RECIPE_EXT = ".assets"

sys.path.insert(0, TOOLS)
import pack_assets  # noqa: E402

# kind -> (fewest, most) fields after the keyword
ROW_FIELDS = {
    "source": (1, 1),
    "palette": (2, 2),
    "sprite": (4, 5),
    "maps": (2, 3),
    "song": (2, 2),
    "raw": (2, 2),
    "text": (2, 2),
    "bake": (3, 4),
}
SPRITE_KINDS = ("palette", "sprite")
PACK_KINDS = ("palette", "sprite", "maps", "song", "raw", "text")


def shown(path):
    """A path as the user reads it: relative to the repository when it is inside it."""
    path = os.path.abspath(path)
    try:
        rel = os.path.relpath(path, ROOT)
    except ValueError:                      # another drive
        rel = path
    if rel.startswith(".."):
        rel = path
    return rel.replace("\\", "/")


class Row:
    def __init__(self, kind, fields, lineno):
        self.kind = kind
        self.fields = fields
        self.lineno = lineno


class Recipe:
    def __init__(self, path):
        self.path = os.path.abspath(path)
        self.dir = os.path.dirname(self.path)
        base = os.path.basename(self.path)
        if not base.endswith(RECIPE_EXT):
            raise SystemExit(f"{shown(path)}: a recipe file ends in {RECIPE_EXT}")
        self.name = base[:-len(RECIPE_EXT)]
        if not re.fullmatch(r"[a-z0-9_]+", self.name):
            raise SystemExit(f"{shown(path)}: the game name '{self.name}' may only use a-z, 0-9 and _")
        self.source = None
        self.rows = []
        self._parse()

    def where(self, row):
        return f"{shown(self.path)}:{row.lineno}"

    def abs(self, rel):
        return os.path.normpath(os.path.join(self.dir, rel))

    def _parse(self):
        if not os.path.isfile(self.path):
            raise SystemExit(f"{shown(self.path)}: no such recipe")
        seen_other = False
        maps_rows = 0
        names = {}
        with open(self.path, encoding="utf-8") as f:
            for lineno, raw in enumerate(f, 1):
                parts = raw.split("#", 1)[0].split()
                if not parts:
                    continue
                kind, fields = parts[0], parts[1:]
                row = Row(kind, fields, lineno)
                if kind not in ROW_FIELDS:
                    raise SystemExit(f"{self.where(row)}: unknown row '{kind}' "
                                     f"(expected one of: {', '.join(ROW_FIELDS)})")
                lo, hi = ROW_FIELDS[kind]
                if not lo <= len(fields) <= hi:
                    need = str(lo) if lo == hi else f"{lo} or {hi}"
                    raise SystemExit(f"{self.where(row)}: '{kind}' takes {need} field(s), got {len(fields)}")
                if kind == "source":
                    if self.source is not None:
                        raise SystemExit(f"{self.where(row)}: a recipe has one 'source' row")
                    self.source = self.abs(fields[0])
                    continue
                if kind in SPRITE_KINDS and seen_other:
                    raise SystemExit(f"{self.where(row)}: 'palette' and 'sprite' rows come before every "
                                     f"other pack row (a clip's id is its pack id)")
                if kind == "sprite" and len(fields) == 5 and not fields[4].startswith("rot="):
                    raise SystemExit(f"{self.where(row)}: the 5th field of 'sprite' is rot=<degrees>")
                if kind in PACK_KINDS and kind not in SPRITE_KINDS:
                    seen_other = True
                if kind == "maps":
                    maps_rows += 1
                    if maps_rows > 1:
                        raise SystemExit(f"{self.where(row)}: a recipe has one 'maps' row "
                                         f"(put every map of the game in that folder)")
                else:
                    key = (kind == "bake", fields[0])        # bake names are a separate namespace
                    if key in names:
                        raise SystemExit(f"{self.where(row)}: the name '{fields[0]}' is already used "
                                         f"on line {names[key]}")
                    names[key] = lineno
                self.rows.append(row)
        if self.source is None:
            raise SystemExit(f"{shown(self.path)}: missing the 'source <game.txt>' row")
        if not os.path.isfile(self.source):
            raise SystemExit(f"{shown(self.path)}: source '{shown(self.source)}' does not exist")


def run(cmd, what):
    r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
    if r.returncode != 0:
        raise SystemExit(f"{what} failed:\n{r.stdout}{r.stderr}".rstrip())
    return r.stdout


def run_tool(script, *args):
    return run([sys.executable, os.path.join(TOOLS, script), *args], f"tools/{script}")


def manifest_rows(path):
    """The asset rows of a pack_assets.py manifest (comments and blank lines dropped)."""
    rows = []
    with open(path, encoding="utf-8") as f:
        for raw in f:
            line = raw.split("#", 1)[0].strip()
            if line:
                rows.append(line)
    return rows


def unit_body(path):
    """The lines between the braces of a generated include (a brace-wrapped compilation unit)."""
    with open(path, encoding="utf-8") as f:
        lines = f.read().splitlines()
    start = next(i for i, l in enumerate(lines) if l.strip() == "{")
    end = max(i for i, l in enumerate(lines) if l.strip() == "}")
    return lines[start + 1:end]


def from_work(work, path):
    """`path` as image_import.py should read it from a list file inside `work`."""
    try:
        rel = os.path.relpath(path, work)
    except ValueError:                      # another drive: no relative path exists
        rel = path
    return rel.replace("\\", "/")


def read_text(path):
    with open(path, "rb") as f:
        return f.read().replace(b"\r\n", b"\n")


def read_bytes(path):
    with open(path, "rb") as f:
        return f.read()


def build(recipe, check=False, stage=False):
    """Build one game. Returns the list of out-of-date messages (always empty unless `check`)."""
    name = recipe.name
    work = os.path.join(ROOT, "build", "games", name)
    shutil.rmtree(work, ignore_errors=True)
    os.makedirs(work)
    tracked_gen = os.path.join(os.path.dirname(recipe.source), "generated")
    gen_dir = os.path.join(work, "generated") if check else tracked_gen
    os.makedirs(gen_dir, exist_ok=True)
    generated = []                          # file names written into gen_dir

    pak = []                                # manifest rows in pack-id order; sources are files in `work`
    body = []                               # the ids include, line by line
    assets = []                             # `const ASSET_...` lines, in pack-id order
    spawns = []                             # `const SPAWN_...` lines

    def add(asset_name, row):
        assets.append(f"const ASSET_{asset_name.upper()} = {len(pak)};")
        pak.append(row)

    # ---- palettes + sprite sheets: one image_import.py run; its ids are the first pack ids ----
    sprite_rows = [r for r in recipe.rows if r.kind in SPRITE_KINDS]
    if sprite_rows:
        list_path = os.path.join(work, "sprites.list")
        with open(list_path, "w", encoding="utf-8") as f:
            for r in sprite_rows:
                if r.kind == "palette":
                    f.write(f"{r.fields[0]} {from_work(work, recipe.abs(r.fields[1]))} - -\n")
                else:
                    cols = [r.fields[0], from_work(work, recipe.abs(r.fields[1])),
                            from_work(work, recipe.abs(r.fields[2])), r.fields[3]] + r.fields[4:]
                    f.write(" ".join(cols) + "\n")
        run_tool("image_import.py", list_path, work)
        pak += manifest_rows(os.path.join(work, "assets.manifest"))
        body += unit_body(os.path.join(work, "sprites.gen.txt"))

    # ---- everything else that is packed, in recipe order ----
    for r in recipe.rows:
        if r.kind == "maps":
            before = os.path.join(work, "before_maps.manifest")
            with open(before, "w", encoding="utf-8") as f:
                f.write("\n".join(pak) + ("\n" if pak else ""))
            args = [recipe.abs(r.fields[0]), recipe.abs(r.fields[1]), work,
                    "--name", name, "--assets", before]
            if len(r.fields) == 3:
                args += ["--sprite-slots", r.fields[2]]
            run_tool("map_set.py", *args)
            for row in manifest_rows(os.path.join(work, "maps.manifest")):
                add(row.split()[0], row)
            spawns += [l.strip() for l in unit_body(os.path.join(work, "maps.gen.txt")) if l.strip()]
        elif r.kind == "song":
            run_tool("mml.py", recipe.abs(r.fields[1]), os.path.join(work, r.fields[0] + ".song"))
            add(r.fields[0], f"{r.fields[0]} raw 0 0 {r.fields[0]}.song")
        elif r.kind in ("raw", "text"):
            ext = ".raw" if r.kind == "raw" else ".txt"
            shutil.copyfile(recipe.abs(r.fields[1]), os.path.join(work, r.fields[0] + ext))
            add(r.fields[0], f"{r.fields[0]} {r.kind} 0 0 {r.fields[0]}{ext}")

    pak_names = [row.split()[0] for row in pak]
    for n in pak_names:
        if pak_names.count(n) > 1:
            raise SystemExit(f"{shown(recipe.path)}: two packed assets are both named '{n}'")

    # ---- the pack ----
    os.makedirs(ROM_DIR, exist_ok=True)
    pak_path = os.path.join(ROM_DIR, name + ".pak")
    if pak:
        manifest = os.path.join(work, "pak.manifest")
        with open(manifest, "w", encoding="utf-8") as f:
            f.write("# name type w h source  (written by build_game.py; row order = pack id)\n")
            f.write("\n".join(pak) + "\n")
        data = pack_assets.build_pack(pack_assets.parse_manifest(manifest))
        with open(pak_path, "wb") as f:
            f.write(data)

    # ---- the ids include ----
    extra = assets + spawns
    if body or extra:
        lines = [f"// Generated by tools/build_game.py from {shown(recipe.path)} -- do not edit.",
                 f"// Every id {name} uses: palettes, clips and their tables, packed assets, spawn types.",
                 "{"]
        lines += body
        if body and extra:
            lines.append("")
        lines += ["    " + c for c in extra]
        lines.append("}")
        ids_name = f"{name}_assets.gen.txt"
        with open(os.path.join(gen_dir, ids_name), "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        generated.append(ids_name)

    # ---- tilemaps compiled into the ROM ----
    for r in recipe.rows:
        if r.kind == "bake":
            out_name = f"{name}_{r.fields[0]}.gen.txt"
            args = [recipe.abs(r.fields[1]), recipe.abs(r.fields[2]), os.path.join(gen_dir, out_name)]
            if len(r.fields) == 4:
                args += ["--name", r.fields[3]]
            run_tool("pixel_map.py", *args)
            generated.append(out_name)

    # ---- the ROM (compiled against the includes next to the source) ----
    run([sys.executable, os.path.join(ROOT, "main.py"), recipe.source, "--save-rom", name], "compiler")
    rom_path = os.path.join(ROM_DIR, name + ".rom")

    print(f"{name}:")
    print(f"  rom   {shown(rom_path)}  ({os.path.getsize(rom_path)} bytes)")
    if pak:
        print(f"  pack  {shown(pak_path)}  ({os.path.getsize(pak_path)} bytes, {len(pak)} assets)")
    for g in generated:
        print(f"  ids   {shown(os.path.join(gen_dir, g))}")

    built = [rom_path] + ([pak_path] if pak else [])
    if stage:
        os.makedirs(STAGE_DIR, exist_ok=True)
        for path in built:
            dst = os.path.join(STAGE_DIR, os.path.basename(path))
            shutil.copyfile(path, dst)
            print(f"  staged {shown(dst)}")

    stale = []
    if check:
        for g in generated:
            tracked = os.path.join(tracked_gen, g)
            if not os.path.isfile(tracked) or read_text(tracked) != read_text(os.path.join(gen_dir, g)):
                stale.append(f"{shown(tracked)} is out of date -- run: python tools/build_game.py {name}")
        for path in built:
            staged = os.path.join(STAGE_DIR, os.path.basename(path))
            if not os.path.isfile(staged):
                print(f"  note: {shown(staged)} is not staged")
            elif read_bytes(staged) != read_bytes(path):
                stale.append(f"{shown(staged)} differs from a fresh build -- run: "
                             f"python tools/build_game.py --stage {name}")
    return stale


def find_recipe(target):
    if target.endswith(RECIPE_EXT):
        return target
    return os.path.join(ROOT, "assets", target, target + RECIPE_EXT)


def main():
    ap = argparse.ArgumentParser(description="Build a game's ROM and asset pack from its recipe.")
    ap.add_argument("games", nargs="*", help="game names, or paths of .assets recipe files")
    ap.add_argument("--all", action="store_true", help="every recipe under assets/")
    ap.add_argument("--stage", action="store_true", help="also copy the ROM and pack into firmware/data/")
    ap.add_argument("--check", action="store_true",
                    help="build under build/ only and report tracked or staged files that are out of date")
    args = ap.parse_args()
    if args.stage and args.check:
        ap.error("--stage and --check do not go together")

    targets = list(args.games)
    if args.all:
        targets += sorted(p for p in glob.glob(os.path.join(ROOT, "assets", "*", "*" + RECIPE_EXT))
                          if os.path.basename(p)[:-len(RECIPE_EXT)] == os.path.basename(os.path.dirname(p)))
    if not targets:
        ap.error("name a game (or pass --all)")

    stale = []
    for target in targets:
        stale += build(Recipe(find_recipe(target)), check=args.check, stage=args.stage)
    if args.check:
        if stale:
            print("OUT OF DATE:")
            for line in stale:
                print("  " + line)
            return 1
        print("up to date")
    return 0


if __name__ == "__main__":
    sys.exit(main())
