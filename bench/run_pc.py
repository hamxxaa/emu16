#!/usr/bin/env python3
"""Measure the benchmark schedule under pc_emu, built from the frozen v0.9-prototip tag.

    python bench/run_pc.py                 # -> bench/results/v0.9/pc_emu.csv
    python bench/run_pc.py --out other.csv --rebuild

Steps:
  1. Ensure a clean git worktree of the tag at ../toy-compiler-v0.9 (created if missing; the script
     never commits or edits tracked files there) and check its HEAD is the tag's commit.
  2. Regenerate bench/schedule.gen.txt, copy bench/ sources into <worktree>/bench/, and compile the
     ROM with the worktree's main.py, so `include "../lib/..."` resolves to the tag's libraries.
  3. Build <worktree>/pc_emu.exe (if missing or --rebuild) exactly as the tag's Makefile does.
  4. Run the whole ROM once (must halt with return == number of steps), then re-run it to every
     step boundary (`--frames N`) and difference the cumulative `instr` counts.

pc_emu counts one batch per run_frame_instructions() call (100k-instruction cap). A guest frame that
needs more than 100k instructions spans several batches. Boot is allowed to (it is excluded from every
step); a measured step is not: the script checks each step boundary lands exactly where the schedule
says, and fails if any step's frames split.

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
DEFAULT_OUT = os.path.join(HERE, "results", "v0.9", "pc_emu.csv")
BATCH_CAP = 100000
ESP32_INSTR_PER_S = 1_900_000                 # measured VM throughput (experiments/REPORT.md)
BUDGET_60FPS = ESP32_INSTR_PER_S // 60        # ~31.6k instr/frame
EMU_SRCS = ["emulator/emu.cpp", "emulator/ppu.cpp", "emulator/apu.cpp", "emulator/pc_emulator_main.cpp"]
BENCH_FILES = ["bench.txt", "schedule.gen.txt", "schedule.json", "gen_schedule.py"]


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


def build_pc_emu(wt, rebuild):
    exe = os.path.join(wt, "pc_emu.exe")
    if rebuild or not os.path.exists(exe):
        print("building pc_emu in the tag worktree")
        run(["g++", "-std=c++17", "-O2", "-static", "-DEMU_COUNT_INSTRUCTIONS"] + EMU_SRCS +
            ["-o", "pc_emu.exe"], wt)
    return exe


def compile_rom(wt):
    gen_schedule.main_write()
    dst = os.path.join(wt, "bench")
    os.makedirs(dst, exist_ok=True)
    for f in BENCH_FILES:
        shutil.copy2(os.path.join(HERE, f), os.path.join(dst, f))
    run([sys.executable, "main.py", "bench/bench.txt", "--save-rom", "bench"], wt)
    return os.path.join(wt, "build", "roms", "bench.rom")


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


class Emu:
    def __init__(self, exe, rom, scratch):
        self.exe, self.rom, self.scratch = exe, rom, scratch
        self.cache = {}

    def at(self, frames):
        """RESULT fields after `frames` batches (0 = before anything ran)."""
        if frames == 0:
            return {"instr": 0, "checksum": "", "halted": "0", "return": "0", "batches": "0"}
        if frames not in self.cache:
            od = os.path.join(self.scratch, str(frames))
            r = run([self.exe, "--rom", self.rom, "--frames", str(frames), "--output-dir", od], REPO)
            res = parse_result(r.stdout)
            res["instr"] = int(res["instr"])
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


def measure(emu, sched, jobs):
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
    wanted = []
    for ms, me in bounds:
        b0, b1 = ms + boot_extra, me + boot_extra
        wanted += [b0 - 2, b0 - 1, b0, b0 + 1, b1 - 1, b1, b1 + 1]
    emu.prefetch(wanted, jobs)

    sep_steady = emu.delta(bounds[0][0] + boot_extra)        # last separator frame of step 0
    rows = []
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
        })
    idle = rows[0]["instr_per_frame"]
    for r in rows:
        r["net_per_frame"] = round(r["instr_per_frame"] - idle, 1)
    meta = {
        "total_frames": total, "batches_total": batches_total, "boot_extra_batches": boot_extra,
        "sep_steady_instr": sep_steady, "final_checksum": full["checksum"], "instr_total": full["instr"],
    }
    return rows, meta


FIELDS = ["step", "id", "spr", "tile", "scroll", "pal", "text", "cpu", "cmd_bytes", "frames", "batches",
          "instr_total", "instr_per_frame", "net_per_frame", "instr_first_frame", "instr_last_frame",
          "pct_of_60fps_budget", "over_60fps_budget", "split_frames", "checksum"]


def write_csv(path, rows):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS, lineterminator="\n")
        w.writeheader()
        for r in rows:
            w.writerow({k: r[k] for k in FIELDS})


def main():
    ap = argparse.ArgumentParser(description="Measure the benchmark under pc_emu built from " + TAG)
    ap.add_argument("--worktree", default=DEFAULT_WORKTREE, help="tag worktree (default ../toy-compiler-v0.9)")
    ap.add_argument("--out", default=DEFAULT_OUT, help="CSV path (default bench/results/v0.9/pc_emu.csv)")
    ap.add_argument("--rebuild", action="store_true", help="rebuild pc_emu.exe in the worktree")
    ap.add_argument("--jobs", type=int, default=os.cpu_count() or 4)
    args = ap.parse_args()

    wt = os.path.abspath(args.worktree)
    commit = ensure_worktree(wt)
    exe = build_pc_emu(wt, args.rebuild)
    rom = compile_rom(wt)
    sched = gen_schedule.load_schedule()
    scratch = os.path.join(wt, "build", "bench_runs")
    os.makedirs(scratch, exist_ok=True)

    rows, meta = measure(Emu(exe, rom, scratch), sched, args.jobs)
    write_csv(args.out, rows)

    print(f"{TAG} ({commit[:7]}): {len(rows)} steps, {meta['total_frames']} frames, "
          f"{meta['batches_total']} batches ({meta['boot_extra_batches']} extra boot batch(es) + 1 halt "
          f"batch), separator {meta['sep_steady_instr']} instr/frame, final checksum {meta['final_checksum']}")
    print(f"{'#':>2} {'id':<10} {'instr/frame':>11} {'net':>9} {'%60fps':>7} {'cmd B':>6}")
    for r in rows:
        mark = "  > 60 fps budget" if r["over_60fps_budget"] == "yes" else ""
        print(f"{r['step']:>2} {r['id']:<10} {r['instr_per_frame']:>11} {r['net_per_frame']:>9} "
              f"{r['pct_of_60fps_budget']:>6}% {r['cmd_bytes']:>6}{mark}")
    print(f"wrote {args.out}")


if __name__ == "__main__":
    main()
