#!/usr/bin/env python3
"""Package the browser simulator and the shipped games as a static website (stdlib only).

Usage:
    python tools/build_site.py [--out build/site]

Copies the simulator page (simulator/*.html, *.css, *.js, emu.wasm) into the output folder and the
games in firmware/data/ into its games/ folder, with a games/games.json listing them. The page
loads that list on start, puts every ROM in its library and boots the menu (simulator/app.js,
_loadBundledGames). The result needs nothing but a static file host.

firmware/data/ is the source because its files are fresh builds of the current sources
(tests/test_shipped_roms.py checks it). bench.rom/bench.pak are left out: they are the benchmark,
not a game. Run `make wasm` first; the WASM core is not tracked.
"""
import argparse
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SIM = ROOT / "simulator"
DATA = ROOT / "firmware" / "data"

PAGE_FILES = ["index.html", "index.css", "app.js", "apu.js", "apu-worklet.js", "debug.js",
              "display.js", "input.js", "wasm.js", "emu.js", "emu.wasm"]
LEFT_OUT = {"bench"}


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", default=str(ROOT / "build" / "site"), help="output folder")
    args = ap.parse_args()
    out = Path(args.out)

    missing = [f for f in PAGE_FILES if not (SIM / f).is_file()]
    if missing:
        sys.exit(f"build_site: missing {', '.join(missing)} in simulator/ (run `make wasm` first)")

    if out.exists():
        shutil.rmtree(out)
    games_dir = out / "games"
    games_dir.mkdir(parents=True)

    for f in PAGE_FILES:
        shutil.copy2(SIM / f, out / f)

    games = []
    for rom in sorted(DATA.glob("*.rom")):
        if rom.stem in LEFT_OUT:
            continue
        entry = {"rom": rom.name}
        shutil.copy2(rom, games_dir / rom.name)
        pak = rom.with_suffix(".pak")
        if pak.is_file():
            shutil.copy2(pak, games_dir / pak.name)
            entry["pak"] = pak.name
        games.append(entry)
    # The menu goes last, so the games come first in its list.
    games.sort(key=lambda g: g["rom"] == "menu.rom")
    (games_dir / "games.json").write_text(json.dumps({"games": games}, indent=2) + "\n",
                                          encoding="utf-8")

    names = ", ".join(g["rom"] for g in games)
    print(f"build_site: {out} ({len(PAGE_FILES)} page files, {len(games)} ROMs: {names})")


if __name__ == "__main__":
    main()
