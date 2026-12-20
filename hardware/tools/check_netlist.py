#!/usr/bin/env python3
"""Compares the netlist KiCad exported (emu16.net) with the connections declared in gen_schematic.PARTS.

ERC proves every pin is connected somewhere; this proves each one is connected to the intended net.
Usage: python check_netlist.py [path/to/emu16.net]
"""
import os
import sys
from collections import defaultdict

sys.path.insert(0, os.path.dirname(__file__))
from sexp import find, find_all, parse  # noqa: E402
import gen_schematic as g  # noqa: E402

path = sys.argv[1] if len(sys.argv) > 1 else os.path.join(g.OUT, "emu16.net")
root = parse(open(path, encoding="utf-8").read())[0]

got = defaultdict(set)
for net in find_all(find(root, "nets"), "net"):
    name = str(find(net, "name")[1]).lstrip("/")
    for node in find_all(net, "node"):
        ref, pin = str(find(node, "ref")[1]), str(find(node, "pin")[1])
        if not ref.startswith("#"):
            got[name].add((ref, pin))

want = defaultdict(set)
for ref, lib_id, value, fp, x, y, nets in g.PARTS:
    if ref.startswith("#"):
        continue
    for pin, net in nets.items():
        if net is not None:
            want[net].add((ref, str(pin)))

ok = True
for net in sorted(set(want) | {n for n in got if not n.startswith("unconnected-")}):
    if want[net] != got.get(net, set()):
        ok = False
        print(f"MISMATCH {net}: missing {sorted(want[net] - got.get(net, set()))} extra {sorted(got.get(net, set()) - want[net])}")
singles = [n for n, nodes in want.items() if len(nodes) < 2]
for n in singles:
    print(f"WARNING single-pin net {n}: {sorted(want[n])}")
print(f"{len(want)} nets checked:", "OK" if ok else "FAILED")
sys.exit(0 if ok else 1)
