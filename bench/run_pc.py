#!/usr/bin/env python3
"""Measure the benchmark schedule under pc_emu, built from the frozen v0.9-prototip tag.

    python bench/run_pc.py                       # -> bench/results/v0.9/{pc_emu,pc_games,opcodes}.csv
    python bench/run_pc.py --rebuild
    python bench/run_pc.py --out-dir bench/results/new --expect bench/results/v0.9/pc_emu.csv

Steps:
  1. Ensure a clean git worktree of the tag at ../toy-compiler-v0.9 (created if missing; the script
     never commits or edits tracked files there) and check its HEAD is the tag's commit.
  2. Regenerate bench/schedule.gen.txt, copy bench/ sources into <worktree>/bench/, and compile the
     ROM with the worktree's main.py, so `include "../lib/..."` resolves to the tag's libraries.
     Build bench.pak (the load axes' assets) next to the ROM with the worktree's tools/pack_assets.py.
  3. Build two pc_emu binaries in the worktree (if missing or --rebuild), exactly as the tag's Makefile
     does: pc_emu.exe counts instructions, pc_emu_hist.exe also counts every executed opcode and
     opcode pair (EMU_OPCODE_HIST).
  4. Run the whole ROM once (must halt with return == number of steps), then re-run it to every
     step boundary (`--frames N`) and difference the cumulative `instr` counts and histograms.
  5. Compile the real games (GAMES below) from the worktree's sources and measure their instructions
     per frame and opcode mix over a fixed window with no input.

pc_emu counts one batch per run_frame_instructions() call (100k-instruction cap). A guest frame that
needs more than 100k instructions spans several batches. Boot is allowed to (it is excluded from every
step); a measured step is not: the script checks each step boundary lands exactly where the schedule
says, and fails if any step's frames split.

Correctness: every step records the framebuffer checksum after its last frame (`checksum`) and after
the next separator's first frame, which draws the step's kernel result (`result_checksum`). With
--expect REF.csv, both are compared with a reference run (e.g. the v0.9 baseline) and any difference
fails the run -- an optimization must make the benchmark faster without changing what it computes.

Writes, in --out-dir (default bench/results/v0.9/):
  pc_emu.csv    one row per benchmark step
  pc_games.csv  one row per real game
  opcodes.csv   executed opcode and opcode-pair counts per step and per game

Stdlib only.
"""
import argparse
import csv
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import gen_schedule  # noqa: E402

TAG = "v0.9-prototip"
DEFAULT_WORKTREE = os.path.normpath(os.path.join(REPO, "..", "toy-compiler-v0.9"))
DEFAULT_OUT_DIR = os.path.join(HERE, "results", "v0.9")
BATCH_CAP = 100000
ESP32_INSTR_PER_S = 1_900_000                 # measured VM throughput (experiments/REPORT.md)
BUDGET_60FPS = ESP32_INSTR_PER_S // 60        # ~31.6k instr/frame
EMU_SRCS = ["emulator/emu.cpp", "emulator/ppu.cpp", "emulator/apu.cpp", "emulator/pc_emulator_main.cpp"]
BENCH_FILES = ["bench.txt", "kernels.txt", "schedule.gen.txt", "layout_pad.gen.txt", "schedule.json",
               "gen_schedule.py"]
CODE_START = 0x8000                           # EmuBackend.CODE_START_ADDRESS
DATA_START = 0x0008                           # EmuBackend.DATA_START_ADDRESS
LAYOUT_PADS = (1, 2, 64, 1000)                # --layout-test: bytes of padding before every global

# Opcode mnemonics by opcode number (emulator/emu.cpp).
OPCODES = ("NOP", "HLT", "LDI_LO", "LDI_HI", "LDI", "STRI", "STR", "LDR", "MOV", "ADD", "SUB", "AND",
           "OR", "XOR", "SHL", "SHR", "CMP", "JZ", "JNZ", "JS", "JNS", "JC", "JNC", "JMP", "PSH", "POP",
           "CAL", "RET", "LDROFF", "STROFF", "MUL", "DIV")

# Real games measured alongside the synthetic steps: (name, source, pak). The pak is a file in the
# worktree, or "tutorial" for the walkthrough's pak, built the way docs/making-a-game.md builds it.
GAMES = (
    ("arena", "examples/arena.txt", "firmware/data/arena.pak"),
    ("block_blast", "examples/block_blast.txt", "firmware/data/block_blast.pak"),
    ("deeper", "examples/tutorial/ch11.txt", "tutorial"),
)
GAME_WARMUP = 60      # frames skipped (boot, asset loads)
GAME_FRAMES = 600     # frames measured after the warmup


def run(cmd, cwd, check=True):
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    if check and r.returncode != 0:
        sys.exit(f"command failed ({r.returncode}): {' '.join(cmd)}\n{r.stdout}\n{r.stderr}")
    return r


def git(args, cwd=REPO, check=True):
    return run(["git"] + args, cwd, check).stdout.strip()


def ensure_worktree(path):
    tag_commit = git(["rev-parse", TAG + "^{commit}"])
    if not os.path.isdir(path):
        print(f"creating worktree {path} at {TAG}")
        git(["worktree", "add", "--detach", path, TAG])
    head = git(["rev-parse", "HEAD"], cwd=path)
    if head != tag_commit:
        sys.exit(f"worktree {path} is at {head[:7]}, expected {TAG} ({tag_commit[:7]})")
    # bench/ is excluded: compile_rom copies the benchmark sources there on every run.
    dirty = [l for l in git(["status", "--porcelain", "--untracked-files=no"], cwd=path).splitlines()
             if l and not l.split(maxsplit=1)[1].startswith("bench/")]
    if dirty:
        sys.exit(f"worktree {path} has modified tracked files:\n" + "\n".join(dirty))
    return tag_commit


def build_pc_emu(wt, rebuild, src=None):
    """(pc_emu.exe, pc_emu_hist.exe) in the worktree, built from its emulator sources (or `src`'s)."""
    exes = []
    for name, extra in (("pc_emu.exe", []), ("pc_emu_hist.exe", ["-DEMU_OPCODE_HIST"])):
        exe = os.path.join(wt, name)
        if rebuild or src or not os.path.exists(exe):
            print(f"building {name} from {src or 'the tag worktree'}")
            run(["g++", "-std=c++17", "-O2", "-static", "-DEMU_COUNT_INSTRUCTIONS"] + extra + EMU_SRCS +
                ["-o", exe], src or wt)
        exes.append(exe)
    return exes


def compile_rom(wt, pad=0):
    """Compile the benchmark (with `pad` bytes of layout padding) and pack its pak; returns the ROM path."""
    gen_schedule.main_write(pad=pad)
    dst = os.path.join(wt, "bench")
    os.makedirs(dst, exist_ok=True)
    for f in BENCH_FILES:
        shutil.copy2(os.path.join(HERE, f), os.path.join(dst, f))
    name = "bench" if pad == 0 else f"bench_pad{pad}"
    run([sys.executable, "main.py", "bench/bench.txt", "--save-rom", name], wt)
    manifest = gen_schedule.write_pak_sources(os.path.join(wt, "build", "bench_pak"))
    run([sys.executable, "tools/pack_assets.py", manifest, os.path.join("build", "roms", name)], wt)
    if pad:
        gen_schedule.write_layout_pad(0)                 # leave the sources as the default build
    return os.path.join(wt, "build", "roms", name + ".rom")


def rom_sizes(name, rom):
    """ROM image size split: CODE starts at 0x8000; DATA's initialized part ends at its last nonzero byte."""
    data = open(rom, "rb").read()
    head = data[:CODE_START]
    last = max((i for i in range(DATA_START, len(head)) if head[i]), default=DATA_START - 1)
    return {"target": name, "rom_bytes": len(data), "code_bytes": max(0, len(data) - CODE_START),
            "data_init_bytes": last + 1 - DATA_START}


def compile_games(wt):
    """{name: rom path}, each ROM with its pak beside it."""
    roms = {}
    for name, src, pak in GAMES:
        rom_name = "bgame_" + name
        run([sys.executable, "main.py", src, "--save-rom", rom_name], wt)
        pak_dst = os.path.join(wt, "build", "roms", rom_name + ".pak")
        if pak == "tutorial":
            out = os.path.join("build", "bench_games", "tutorial_assets")
            run([sys.executable, "tools/image_import.py", "assets/sprites/tutorial/tutorial.list", out], wt)
            run([sys.executable, "tools/pack_assets.py", os.path.join(out, "assets.manifest"),
                 os.path.join("build", "roms", rom_name)], wt)
        else:
            shutil.copy2(os.path.join(wt, pak), pak_dst)
        roms[name] = os.path.join(wt, "build", "roms", rom_name + ".rom")
    return roms


def parse_result(stdout):
    line = next((l for l in stdout.splitlines() if l.startswith("RESULT ")), None)
    if line is None:
        raise RuntimeError("no RESULT line:\n" + stdout)
    out = {}
    for tok in line.split()[1:]:
        if "=" in tok:
            k, v = tok.split("=", 1)
            out[k] = v
    return out


def read_hist(path):
    """{('op', a): n, ('pair', a, b): n} from pc_emu_hist's ophist.txt."""
    hist = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            p = line.split()
            if p and p[0] == "op":
                hist[("op", int(p[1]))] = int(p[2])
            elif p and p[0] == "pair":
                hist[("pair", int(p[1]), int(p[2]))] = int(p[3])
    return hist


def hist_delta(h1, h0):
    return {k: h1.get(k, 0) - h0.get(k, 0) for k in set(h1) | set(h0) if h1.get(k, 0) != h0.get(k, 0)}


class Emu:
    def __init__(self, exe, rom, scratch, hist=False):
        self.exe, self.rom, self.scratch, self.hist = exe, rom, scratch, hist
        self.cache = {}

    def at(self, frames):
        """RESULT fields after `frames` batches (0 = before anything ran)."""
        if frames == 0:
            return {"instr": 0, "checksum": "", "halted": "0", "return": "0", "batches": "0", "hist": {}}
        if frames not in self.cache:
            od = os.path.join(self.scratch, ("h" if self.hist else "") + str(frames))
            r = run([self.exe, "--rom", self.rom, "--frames", str(frames), "--output-dir", od,
                     "--virtual-clock"], REPO)
            res = parse_result(r.stdout)
            res["instr"] = int(res["instr"])
            if self.hist:
                hp = os.path.join(od, "ophist.txt")
                if not os.path.exists(hp):
                    sys.exit(f"{self.exe} wrote no ophist.txt: its emulator has no EMU_OPCODE_HIST")
                res["hist"] = read_hist(hp)
            shutil.rmtree(od, ignore_errors=True)
            self.cache[frames] = res
        return self.cache[frames]

    def prefetch(self, frame_list, jobs):
        todo = sorted({f for f in frame_list if f > 0 and f not in self.cache})
        with ThreadPoolExecutor(max_workers=jobs) as ex:
            list(ex.map(self.at, todo))

    def instr(self, frames):
        return self.at(frames)["instr"]

    def delta(self, frames):
        """Instructions executed in batch number `frames` (1-based)."""
        return self.instr(frames) - self.instr(frames - 1)


def measure(emu, hemu, sched, jobs):
    steps = sched["steps"]
    n = len(steps)
    total = gen_schedule.total_frames(sched)

    full = emu.at(total + 64)                     # past the end: runs until HLT
    if full["halted"] != "1" or int(full["return"]) != n:
        sys.exit(f"full run did not halt with return={n}: {full}")
    batches_total = int(full["batches"])

    # Boot batches beyond its first frame: leading batches that hit the 100k cap.
    boot_extra = 0
    while emu.delta(boot_extra + 1) == BATCH_CAP:
        boot_extra += 1
    if batches_total != total + 1 + boot_extra:
        sys.exit(f"batch count {batches_total} != {total} frames + 1 halt batch + {boot_extra} boot "
                 f"batches: some measured or separator frame exceeded {BATCH_CAP} instructions")

    bounds = gen_schedule.boundaries(sched)
    wanted, hwanted = [], []
    for ms, me in bounds:
        b0, b1 = ms + boot_extra, me + boot_extra
        wanted += [b0 - 2, b0 - 1, b0, b0 + 1, b1 - 1, b1, b1 + 1]
        hwanted += [b0, b1]
    emu.prefetch(wanted, jobs)
    hemu.prefetch(hwanted, jobs)

    sep_steady = emu.delta(bounds[0][0] + boot_extra)        # last separator frame of step 0
    rows, hists = [], []
    for i, (s, (ms, me)) in enumerate(zip(steps, bounds)):
        b0, b1 = ms + boot_extra, me + boot_extra
        if emu.delta(b0) != sep_steady or emu.delta(b0 - 1) != sep_steady:
            sys.exit(f"step {i} ({s['id']}): boundary misaligned (separator frame cost "
                     f"{emu.delta(b0)} != {sep_steady})")
        frames = me - ms
        instr_total = emu.instr(b1) - emu.instr(b0)
        first, last = emu.delta(b0 + 1), emu.delta(b1)
        peak = max(first, last)
        rows.append({
            "step": i,
            "id": s["id"],
            "spr": s["spr"], "tile": s["tile"], "scroll": s["scroll"],
            "pal": s["pal"], "text": s["text"], "cpu": s["cpu"],
            "load_ram": s["load_ram"], "load_ppu": s["load_ppu"],
            "kern": s["kern"], "kern_reps": s["kern_reps"],
            "cmd_bytes": gen_schedule.step_cmd_bytes(s),
            "frames": frames,
            "batches": frames,
            "instr_total": instr_total,
            "instr_per_frame": round(instr_total / frames, 1),
            "instr_first_frame": first,
            "instr_last_frame": last,
            "pct_of_60fps_budget": round(100.0 * instr_total / frames / BUDGET_60FPS, 1),
            "over_60fps_budget": "yes" if instr_total / frames > BUDGET_60FPS else "no",
            "split_frames": "yes" if peak >= BATCH_CAP else "no",
            "checksum": emu.at(b1)["checksum"],
            "result_checksum": emu.at(b1 + 1)["checksum"],
        })
        hists.append((s["id"], frames, hist_delta(hemu.at(b1)["hist"], hemu.at(b0)["hist"])))
    idle = rows[0]["instr_per_frame"]
    for r in rows:
        r["net_per_frame"] = round(r["instr_per_frame"] - idle, 1)
        if r["kern"]:
            r["instr_per_rep"] = round((r["instr_per_frame"] - idle) / r["kern_reps"], 1)
    meta = {
        "total_frames": total, "batches_total": batches_total, "boot_extra_batches": boot_extra,
        "sep_steady_instr": sep_steady, "final_checksum": full["checksum"], "instr_total": full["instr"],
    }
    return rows, hists, meta


def measure_games(exe, hexe, roms, scratch, jobs):
    rows, hists = [], []
    a, b = GAME_WARMUP, GAME_WARMUP + GAME_FRAMES
    emus = {}
    for name, rom in roms.items():
        e = Emu(exe, rom, os.path.join(scratch, "game_" + name))
        h = Emu(hexe, rom, os.path.join(scratch, "game_" + name), hist=True)
        os.makedirs(e.scratch, exist_ok=True)
        emus[name] = (e, h)
    with ThreadPoolExecutor(max_workers=jobs) as ex:
        futures = []
        for e, h in emus.values():
            futures += [ex.submit(e.at, a), ex.submit(e.at, b), ex.submit(h.at, a), ex.submit(h.at, b)]
        for f in futures:
            f.result()
    for name, (e, h) in emus.items():
        end = e.at(b)
        instr = end["instr"] - e.at(a)["instr"]
        batches = int(end["batches"]) - a
        rows.append({
            "game": name, "warmup_frames": a, "frames": GAME_FRAMES, "batches": batches,
            "halted": end["halted"], "instr_total": instr,
            "instr_per_frame": round(instr / max(batches, 1), 1),
            "pct_of_60fps_budget": round(100.0 * instr / max(batches, 1) / BUDGET_60FPS, 1),
            "checksum": end["checksum"],
        })
        hists.append(("game:" + name, max(batches, 1), hist_delta(h.at(b)["hist"], h.at(a)["hist"])))
    return rows, hists


FIELDS = ["step", "id", "spr", "tile", "scroll", "pal", "text", "cpu", "load_ram", "load_ppu", "kern",
          "kern_reps", "cmd_bytes", "frames", "batches", "instr_total", "instr_per_frame", "net_per_frame",
          "instr_per_rep", "instr_first_frame", "instr_last_frame", "pct_of_60fps_budget",
          "over_60fps_budget", "split_frames", "checksum", "result_checksum"]
GAME_FIELDS = ["game", "warmup_frames", "frames", "batches", "halted", "instr_total", "instr_per_frame",
               "pct_of_60fps_budget", "checksum"]
OP_FIELDS = ["scope", "kind", "first", "second", "count", "per_frame", "share_pct"]
SIZE_FIELDS = ["target", "rom_bytes", "code_bytes", "data_init_bytes"]


def write_csv(path, fields, rows):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields, lineterminator="\n", restval="")
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in fields})


def opcode_rows(hists):
    """Long-format rows: per scope, every opcode then every opcode pair, most frequent first."""
    out = []
    for scope, frames, h in hists:
        ops = sorted(((k[1], v) for k, v in h.items() if k[0] == "op"), key=lambda t: (-t[1], t[0]))
        pairs = sorted(((k[1], k[2], v) for k, v in h.items() if k[0] == "pair"), key=lambda t: (-t[2], t[0], t[1]))
        tot_ops = sum(v for _, v in ops) or 1
        tot_pairs = sum(v for _, _, v in pairs) or 1
        for a, v in ops:
            out.append({"scope": scope, "kind": "op", "first": OPCODES[a], "second": "", "count": v,
                        "per_frame": round(v / frames, 1), "share_pct": round(100.0 * v / tot_ops, 2)})
        for a, b, v in pairs:
            out.append({"scope": scope, "kind": "pair", "first": OPCODES[a], "second": OPCODES[b], "count": v,
                        "per_frame": round(v / frames, 1), "share_pct": round(100.0 * v / tot_pairs, 2)})
    return out


def layout_test(wt, exe, sched, rows, scratch, jobs):
    """Recompile the benchmark with padding in front of every global and check that every step's
    observable outputs (checksum, result_checksum) are unchanged. Returns a list of mismatches."""
    bad = []
    bounds = gen_schedule.boundaries(sched)
    for pad in LAYOUT_PADS:
        rom = compile_rom(wt, pad)
        emu = Emu(exe, rom, os.path.join(scratch, f"pad{pad}"))
        os.makedirs(emu.scratch, exist_ok=True)
        boot_extra = 0
        while emu.delta(boot_extra + 1) == BATCH_CAP:
            boot_extra += 1
        wanted = []
        for _, me in bounds:
            wanted += [me + boot_extra, me + boot_extra + 1]
        emu.prefetch(wanted, jobs)
        n_bad = 0
        for r, (_, me) in zip(rows, bounds):
            got = (emu.at(me + boot_extra)["checksum"], emu.at(me + boot_extra + 1)["checksum"])
            if got != (r["checksum"], r["result_checksum"]):
                bad.append(f"pad {pad}: {r['id']}: {got} != {(r['checksum'], r['result_checksum'])}")
                n_bad += 1
        print(f"layout test: pad {pad:>4} bytes -> {len(rows) - n_bad}/{len(rows)} steps unchanged")
    return bad


def check_expect(rows, ref_path):
    """List of mismatches between this run's checksums and a reference pc_emu.csv, per step id."""
    with open(ref_path, newline="", encoding="utf-8") as f:
        ref = {r["id"]: r for r in csv.DictReader(f)}
    bad = []
    for r in rows:
        e = ref.get(r["id"])
        if e is None:
            continue
        for col in ("checksum", "result_checksum"):
            if e.get(col) and e[col] != r[col]:
                bad.append(f"{r['id']}: {col} {r[col]} != reference {e[col]}")
    return bad


def main():
    ap = argparse.ArgumentParser(description="Measure the benchmark under pc_emu built from " + TAG)
    ap.add_argument("--worktree", default=DEFAULT_WORKTREE, help="tag worktree (default ../toy-compiler-v0.9)")
    ap.add_argument("--out-dir", default=DEFAULT_OUT_DIR, help="output directory (default bench/results/v0.9)")
    ap.add_argument("--rebuild", action="store_true", help="rebuild the pc_emu binaries in the worktree")
    ap.add_argument("--expect", help="reference pc_emu.csv whose checksums every step must match")
    ap.add_argument("--no-games", action="store_true", help="skip the real-game measurements")
    ap.add_argument("--emu-src", help="build pc_emu from this checkout's emulator/ instead of the tag's "
                    "(the result is no longer a pure tag measurement; for trying instrumentation changes)")
    ap.add_argument("--layout-test", action="store_true",
                    help=f"also recompile with {LAYOUT_PADS} bytes of padding before every global and check "
                         "that no observable output changes")
    ap.add_argument("--jobs", type=int, default=os.cpu_count() or 4)
    args = ap.parse_args()

    wt = os.path.abspath(args.worktree)
    commit = ensure_worktree(wt)
    exe, hexe = build_pc_emu(wt, args.rebuild, os.path.abspath(args.emu_src) if args.emu_src else None)
    rom = compile_rom(wt)
    sched = gen_schedule.load_schedule()
    scratch = os.path.join(wt, "build", "bench_runs")
    os.makedirs(scratch, exist_ok=True)

    rows, hists, meta = measure(Emu(exe, rom, scratch), Emu(hexe, rom, scratch, hist=True), sched, args.jobs)
    write_csv(os.path.join(args.out_dir, "pc_emu.csv"), FIELDS, rows)

    print(f"{TAG} ({commit[:7]}): {len(rows)} steps, {meta['total_frames']} frames, "
          f"{meta['batches_total']} batches ({meta['boot_extra_batches']} extra boot batch(es) + 1 halt "
          f"batch), separator {meta['sep_steady_instr']} instr/frame, final checksum {meta['final_checksum']}")
    print(f"{'#':>2} {'id':<12} {'instr/frame':>11} {'net':>9} {'%60fps':>7} {'cmd B':>6}")
    for r in rows:
        mark = "  > 60 fps budget" if r["over_60fps_budget"] == "yes" else ""
        rep = f"  ({r['instr_per_rep']} instr/rep)" if r["kern"] else ""
        print(f"{r['step']:>2} {r['id']:<12} {r['instr_per_frame']:>11} {r['net_per_frame']:>9} "
              f"{r['pct_of_60fps_budget']:>6}% {r['cmd_bytes']:>6}{mark}{rep}")

    sizes = [rom_sizes("bench", rom)]
    if not args.no_games:
        groms = compile_games(wt)
        grows, ghists = measure_games(exe, hexe, groms, scratch, args.jobs)
        hists += ghists
        sizes += [rom_sizes(name, path) for name, path in groms.items()]
        write_csv(os.path.join(args.out_dir, "pc_games.csv"), GAME_FIELDS, grows)
        for g in grows:
            print(f"game {g['game']:<12} {g['instr_per_frame']:>9} instr/frame  {g['pct_of_60fps_budget']:>6}%"
                  f"  ({g['batches']} batches over {g['frames']} frames)")
    write_csv(os.path.join(args.out_dir, "opcodes.csv"), OP_FIELDS, opcode_rows(hists))
    write_csv(os.path.join(args.out_dir, "rom_sizes.csv"), SIZE_FIELDS, sizes)
    for z in sizes:
        print(f"size {z['target']:<12} rom {z['rom_bytes']:>6} B  code {z['code_bytes']:>6} B  "
              f"initialized data {z['data_init_bytes']:>6} B")
    print(f"wrote {args.out_dir}")

    failed = False
    if args.layout_test:
        bad = layout_test(wt, exe, sched, rows, scratch, args.jobs)
        if bad:
            print(f"{len(bad)} layout-dependent output(s):")
            for b in bad:
                print("   ", b)
            failed = True
        else:
            print("layout test passed: no observable output depends on where globals are placed")
    if args.expect:
        bad = check_expect(rows, args.expect)
        if bad:
            print(f"{len(bad)} checksum mismatch(es) against {args.expect}:")
            for b in bad:
                print("   ", b)
            failed = True
        else:
            print(f"all checksums match {args.expect}")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
