#!/usr/bin/env python3
"""The files a clone ships are fresh builds of the current sources: every generated include next to
a game's source, and every ROM and pack staged in firmware/data/. Runs tools/build_game.py --check
on every recipe, then compares menu.rom, which has no assets and so no recipe. STDLIB only."""
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def main():
    r = subprocess.run([sys.executable, os.path.join(ROOT, "tools", "build_game.py"), "--check", "--all"],
                       capture_output=True, text=True, cwd=ROOT)
    print(r.stdout, r.stderr)
    ok = r.returncode == 0

    r = subprocess.run([sys.executable, "main.py", "examples/menu.txt", "--save-rom", "menu"],
                       capture_output=True, text=True, cwd=ROOT)
    if r.returncode != 0:
        print("menu failed to compile:\n", r.stdout, r.stderr)
        return 1
    staged = os.path.join(ROOT, "firmware", "data", "menu.rom")
    if os.path.isfile(staged):
        with open(staged, "rb") as a, open(os.path.join(ROOT, "build", "roms", "menu.rom"), "rb") as b:
            same = a.read() == b.read()
        print(("PASS " if same else "FAIL ") + "firmware/data/menu.rom is a fresh build of examples/menu.txt")
        if not same:
            print("  run: python main.py examples/menu.txt --save-rom menu, "
                  "then copy build/roms/menu.rom to firmware/data/")
        ok = ok and same

    print("ALL PASS" if ok else "SOME FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
