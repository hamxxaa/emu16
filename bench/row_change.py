#!/usr/bin/env python3
"""How much of the screen changes from one frame to the next: the data behind the D2 candidate
(push only the changed rows instead of the whole 160x128 frame).

    python bench/row_change.py            # -> bench/results/v0.9/row_change.csv

Runs pc_emu (built from this checkout's emulator/ with --row-stats, which only adds an output to the
host shim) on the benchmark ROM and the three games of the tag worktree, and records for every frame
how many framebuffer rows differ from the previous frame and the span from the first to the last
changed row. A partial push sends one window, so the span is what D2 could push.

Per benchmark step (measured frames only, the first one after the separator dropped) and per game
(60 warmup frames, then 600; idle = no input, held = RIGHT held so the player and camera move):
    changed_pct    share of frames in which anything changed
    rows_mean      mean changed rows over the changed frames (of 128)
    span_mean      mean first-to-last span over the changed frames (of 128)
    push_saved_pct share of the full-frame push time D2 would save: mean of (1 - span/128) over all
                   frames that push
For benchmark steps the single-chip work time is known (esp32_single.csv), so the D2 upper bound is
also given as a share of the frame: gain_pct = push_us x (1 - span/128) / work_us. Games have no
hardware timing; their gain_pct uses an estimated single-chip frame (instructions / VM speed of the
CPU_20K step + compose + convert + push on changing frames), and is marked estimated.
"""
import csv
import os
import statistics
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import gen_schedule  # noqa: E402
import run_pc  # noqa: E402

REPO = run_pc.REPO
RESULTS = run_pc.DEFAULT_OUT_DIR
ROWS = 128
PUSH_US = 9350          # full-frame push, v0.9 (constant)
CONVERT_US = 950        # RGB565 conversion, v0.9
COMPOSE_US = 700        # typical compose of a game-sized scene, v0.9 light steps
GAME_INPUTS = (("idle", None), ("held", 4))
FIELDS = ["target", "input", "frames", "changed_pct", "rows_mean", "span_mean", "push_saved_pct",
          "work_us", "gain_pct", "gain_estimated"]


def build_exe():
    exe = os.path.join(REPO, "build", "pc_emu_rows.exe")
    os.makedirs(os.path.dirname(exe), exist_ok=True)
    run_pc.run(["g++", "-std=c++17", "-O2", "-static", "-DEMU_COUNT_INSTRUCTIONS"] + run_pc.EMU_SRCS +
               ["-o", exe], REPO)
    return exe


def row_stats(exe, rom, frames, hold=None):
    out = os.path.join(REPO, "build", "row_stats", os.path.basename(rom) + (f"_hold{hold}" if hold else ""))
    os.makedirs(out, exist_ok=True)
    path = os.path.join(out, "rows.csv")
    cmd = [exe, "--rom", rom, "--frames", str(frames), "--output-dir", out, "--virtual-clock",
           "--row-stats", path]
    if hold is not None:
        cmd += ["--hold-input", str(hold)]
    subprocess.run(cmd, cwd=REPO, check=True, capture_output=True)
    with open(path, newline="") as f:
        return [(int(r["changed_rows"]), int(r["first_row"]), int(r["last_row"])) for r in csv.DictReader(f)]


def summarize(frames):
    changed = [(n, a, b) for n, a, b in frames if n > 0]
    spans = [b - a + 1 for _, a, b in changed]
    saved = [1 - s / ROWS for s in spans]
    return {
        "frames": len(frames),
        "changed_pct": 100 * len(changed) / len(frames),
        "rows_mean": statistics.mean(n for n, _, _ in changed) if changed else 0.0,
        "span_mean": statistics.mean(spans) if spans else 0.0,
        "push_saved_pct": 100 * statistics.mean(saved) if saved else 0.0,
        "saved_us_per_frame": PUSH_US * sum(saved) / len(frames),
        "changed_share": len(changed) / len(frames),
    }


def main():
    wt = run_pc.DEFAULT_WORKTREE
    run_pc.ensure_worktree(wt)
    exe = build_exe()
    sched = gen_schedule.load_schedule()
    bench = run_pc.compile_rom(wt)
    games = run_pc.compile_games(wt)
    single = {r["id"]: r for r in csv.DictReader(open(os.path.join(RESULTS, "esp32_single.csv"),
                                                      newline="", encoding="utf-8"))}
    pc = {r["id"]: r for r in csv.DictReader(open(os.path.join(RESULTS, "pc_emu.csv"), newline="",
                                                  encoding="utf-8"))}
    pc_games = {r["game"]: r for r in csv.DictReader(open(os.path.join(RESULTS, "pc_games.csv"),
                                                          newline="", encoding="utf-8"))}
    mips = float(single["CPU_20K"]["mips_vm"])

    rows = []
    frames = row_stats(exe, bench, gen_schedule.total_frames(sched))
    for (start, end), step in zip(gen_schedule.boundaries(sched), sched["steps"]):
        s = summarize(frames[start + 1:end])
        work = float(single[step["id"]]["work_us"])
        push = float(single[step["id"]]["push_us"])
        gain = push * s["push_saved_pct"] / 100 / work * 100 if s["changed_share"] else 0.0
        rows.append({"target": step["id"], "input": "", **s, "work_us": work, "gain_pct": gain,
                     "gain_estimated": "no"})

    for name, rom in games.items():
        for label, hold in GAME_INPUTS:
            fr = row_stats(exe, rom, run_pc.GAME_WARMUP + run_pc.GAME_FRAMES, hold)
            s = summarize(fr[run_pc.GAME_WARMUP:])
            vm = float(pc_games[name]["instr_per_frame"]) / mips
            work = vm + COMPOSE_US + CONVERT_US + s["changed_share"] * PUSH_US
            rows.append({"target": name, "input": label, **s, "work_us": work,
                         "gain_pct": s["saved_us_per_frame"] / work * 100, "gain_estimated": "yes"})

    out = os.path.join(RESULTS, "row_change.csv")
    with open(out, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({k: (f"{v:.1f}" if isinstance(v, float) else v) for k, v in r.items()})
    for r in rows:
        if r["changed_pct"] > 0:
            print(f"{r['target']:12} {r['input']:5} changed {r['changed_pct']:5.1f}%  rows {r['rows_mean']:5.1f}"
                  f"  span {r['span_mean']:5.1f}  push saved {r['push_saved_pct']:5.1f}%"
                  f"  gain {r['gain_pct']:5.1f}%{' (est.)' if r['gain_estimated'] == 'yes' else ''}")
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
