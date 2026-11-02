#!/usr/bin/env python3
"""Turn a saved ESP32 serial log of one benchmark run into a per-step CSV.

    python bench/parse_serial.py esp32_single.log --config single
    python bench/parse_serial.py esp32_cpu.log    --config cpu
    python bench/parse_serial.py esp32_ppu.log    --config ppu

The firmware prints one rolling-average line about once per second:
    single:  == FPS n | emulate x, convert+push y (us/frame) ==
    cpu:     == FPS n | emulate x us/frame ==
Every step of the benchmark ROM is preceded by a separator whose frames run a fixed burn far heavier
than any measured step, so separators show up as plateaus of the highest emulate times in the log.
The parser finds those plateaus (lines with emulate >= --sep-frac x the plateau level), expects one
per step plus the final DONE separator, and assigns the lines between consecutive plateaus to the
steps in schedule order. The first and last line of each step segment straddle a transition and are
dropped; the rest are averaged. Lines before the first plateau (boot menu) and after the last (DONE,
CPU halted) are ignored.

A measurement build (*_prof env) also prints a phase breakdown every 250 ms, on every
board including the ppu one (see firmware/src/profile.h):
    PROF n=<frames> win=<ms> frame=<avg>/<max> vm=<avg>/<max> ... pushed=<n> bytes=<n> msgs=<n>
PROF lines are segmented the same way -- separators are the plateaus of vm+sys on single/cpu, and of
the per-frame wall time on ppu (separators run at ~18 fps there) -- and each phase's per-frame mean
and worst single frame are added to the CSV, with derived columns (decode, PPU busy %, the part of
the frame no phase covers, VM throughput).

If bench/results/v0.9/pc_emu.csv exists, its instructions/frame are joined in and an effective
throughput (instructions per emulate-microsecond = M instr/s) is derived per step.

Writes bench/results/v0.9/esp32_<config>.csv by default. Stdlib only.
"""
import argparse
import csv
import os
import re
import statistics
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import gen_schedule  # noqa: E402

RESULTS = os.path.join(HERE, "results", "v0.9")
RE_SINGLE = re.compile(r"== FPS (\d+) \| emulate (\d+), convert\+push (\d+) \(us/frame\) ==")
RE_CPU = re.compile(r"== FPS (\d+) \| emulate (\d+) us/frame ==")
RE_PROF = re.compile(r"PROF (n=.*)$")
PHASES = ("frame", "vm", "sys", "submit", "dma", "upload", "load", "wait", "xfer",
          "recv", "write", "compose", "convert", "cmp", "push", "idle", "print")
COUNTERS = ("pushed", "bytes", "msgs")
# Phases that together make up a frame. Nested ones (submit/dma/upload/load inside sys, wait/xfer
# inside the PPU syscalls, compose inside submit or recv) are left out so nothing counts twice.
TOP_PHASES = {
    "single": ("vm", "sys", "convert", "cmp", "push", "idle", "print"),
    "cpu": ("vm", "sys", "idle", "print"),
    "ppu": ("wait", "recv", "write", "convert", "push", "print"),
}


def read_lines(path, config):
    """[(fps, emulate_us, convert_push_us or None)] in log order."""
    rx = RE_SINGLE if config == "single" else RE_CPU
    out = []
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        for raw in f:
            m = rx.search(raw)
            if not m:
                continue
            fps, emu = int(m.group(1)), int(m.group(2))
            cp = int(m.group(3)) if config == "single" else None
            out.append((fps, emu, cp))
    return out


def read_prof(path):
    """[{'n': int, 'win': int, '<phase>': (avg, max), '<counter>': int}] in log order."""
    out = []
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        for raw in f:
            m = RE_PROF.search(raw.strip())
            if not m:
                continue
            rec = {}
            for kv in m.group(1).split():
                k, _, v = kv.partition("=")
                try:
                    rec[k] = tuple(int(x) for x in v.split("/")) if "/" in v else int(v)
                except ValueError:
                    break
            if all(p in rec for p in PHASES) and all(c in rec for c in COUNTERS) and rec.get("n"):
                out.append(rec)
    return out


def detect_config(path):
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        text = f.read()
    if RE_SINGLE.search(text):
        return "single"
    if RE_CPU.search(text):
        return "cpu"
    if re.search(r"PROF n=", text):
        return "ppu"
    return None


def prof_signal(rec, config):
    """The value whose plateaus mark separators in a PROF log."""
    if config == "ppu":
        return rec["frame"][0]
    return rec["vm"][0] + rec["sys"][0]


def find_plateaus(signal, sep_frac):
    """Index runs [(start, end_exclusive)] of separator lines, and the threshold used."""
    emus = list(signal)
    top = sorted(emus)[int(0.99 * (len(emus) - 1))]  # not max: one long boot frame must not set the level
    plateau = statistics.median([e for e in emus if e >= 0.9 * top])
    thresh = sep_frac * plateau
    runs = []
    i = 0
    while i < len(emus):
        if emus[i] >= thresh:
            j = i
            while j < len(emus) and emus[j] >= thresh:
                j += 1
            runs.append((i, j))
            i = j
        else:
            i += 1
    return runs, thresh, plateau


def segment(signal, sched, sep_frac):
    steps = sched["steps"]
    runs, thresh, plateau = find_plateaus(signal, sep_frac)
    need = len(steps) + 1
    if len(runs) != need:
        raise SystemExit(
            f"found {len(runs)} separator plateaus, expected {need} ({len(steps)} steps + DONE) "
            f"(threshold {thresh:.0f} us = {sep_frac} x plateau {plateau:.0f} us). "
            f"Plateau line ranges: {runs[:12]}{' ...' if len(runs) > 12 else ''}. "
            f"Check the log covers the whole run (start capture before launching bench, stop after "
            f"DONE), or adjust --sep-frac.")
    segs = []
    for k in range(len(steps)):
        a, b = runs[k][1], runs[k + 1][0]           # lines strictly between plateau k and k+1
        segs.append((a, b))
    return segs, thresh, plateau


def load_pc(path):
    if not os.path.exists(path):
        return {}
    with open(path, newline="", encoding="utf-8") as f:
        return {r["id"]: float(r["instr_per_frame"]) for r in csv.DictReader(f)}


def mean(v):
    return round(statistics.fmean(v), 1) if v else ""


def analyse(lines, sched, config, sep_frac, pc):
    segs, thresh, plateau = segment([l[1] for l in lines], sched, sep_frac)
    rows = []
    for i, (s, (a, b)) in enumerate(zip(sched["steps"], segs)):
        seg = lines[a:b]
        used = seg[1:-1]
        fps = [l[0] for l in used]
        emu = [l[1] for l in used]
        row = {
            "step": i, "id": s["id"],
            "lines_total": len(seg), "lines_used": len(used),
            "fps_mean": mean(fps),
            "fps_min": min(fps) if fps else "", "fps_max": max(fps) if fps else "",
            "emulate_us": mean(emu),
        }
        if config == "single":
            cp = [l[2] for l in used]
            row["convert_push_us"] = mean(cp)
            row["frame_work_us"] = mean([e + c for e, c in zip(emu, cp)])
        ipf = pc.get(s["id"])
        row["pc_instr_per_frame"] = ipf if ipf is not None else ""
        row["mips_eff"] = round(ipf / statistics.fmean(emu), 3) if (ipf is not None and emu) else ""
        rows.append(row)
    return rows, thresh, plateau


def analyse_prof(recs, sched, config, sep_frac, pc):
    """Per step: each phase's mean per-frame time and worst single frame, plus derived columns."""
    segs, thresh, plateau = segment([prof_signal(r, config) for r in recs], sched, sep_frac)
    rows = []
    for i, (s, (a, b)) in enumerate(zip(sched["steps"], segs)):
        used = recs[a:b][1:-1]
        row = {"step": i, "id": s["id"], "prof_lines": len(used)}
        if not used:
            rows.append(row)
            continue
        frames = sum(r["n"] for r in used)
        row["prof_fps"] = round(1000.0 * frames / sum(r["win"] for r in used), 1)
        for p in PHASES:
            row[f"{p}_us"] = mean([r[p][0] for r in used])
            row[f"{p}_max_us"] = max(r[p][1] for r in used)
        for c in COUNTERS:
            row[f"{c}_per_frame"] = round(sum(r[c] for r in used) / frames, 2)
        row["unaccounted_us"] = round(row["frame_us"] - sum(row[f"{p}_us"] for p in TOP_PHASES[config]), 1)
        if config == "ppu":
            row["busy_us"] = round(row["frame_us"] - row["wait_us"], 1)
        else:
            row["work_us"] = round(row["frame_us"] - row["idle_us"], 1)
        if config == "single":
            row["decode_us"] = round(row["submit_us"] - row["compose_us"], 1)
        if config == "ppu":
            row["decode_us"] = round(row["recv_us"] - row["compose_us"], 1)
            row["busy_pct"] = round(100.0 * (1 - row["wait_us"] / row["frame_us"]), 1) if row["frame_us"] else ""
        else:
            ipf = pc.get(s["id"])
            row["mips_vm"] = round(ipf / row["vm_us"], 3) if (ipf is not None and row["vm_us"]) else ""
        rows.append(row)
    return rows, thresh, plateau


def fields(config, with_fps, with_prof):
    f = ["step", "id"]
    if with_fps:
        f += ["lines_total", "lines_used", "fps_mean", "fps_min", "fps_max", "emulate_us"]
        if config == "single":
            f += ["convert_push_us", "frame_work_us"]
        f += ["pc_instr_per_frame", "mips_eff"]
    if with_prof:
        f += ["prof_lines", "prof_fps"]
        for p in PHASES:
            f += [f"{p}_us", f"{p}_max_us"]
        f += [f"{c}_per_frame" for c in COUNTERS] + ["unaccounted_us", "busy_us" if config == "ppu" else "work_us"]
        if config in ("single", "ppu"):
            f.append("decode_us")
        f.append("busy_pct" if config == "ppu" else "mips_vm")
    return f


def parse_one(path, config, sched, sep_frac, pc):
    """Per-step rows for one log, plus the lines it found (for the summary)."""
    lines = read_lines(path, config) if config != "ppu" else []
    recs = read_prof(path)
    if config != "ppu" and not lines:
        sys.exit(f"{path}: no '{config}' FPS lines found")
    if config == "ppu" and not recs:
        sys.exit(f"{path}: no PROF lines found (flash the ppu_prof env)")
    rows = [{"step": i, "id": s["id"]} for i, s in enumerate(sched["steps"])]
    if lines:
        rows, thresh, plateau = analyse(lines, sched, config, sep_frac, pc)
        print(f"{os.path.basename(path)}: {len(lines)} FPS lines, separator plateau {plateau:.0f} us "
              f"(threshold {thresh:.0f})")
    if recs:
        prof_rows, thresh, plateau = analyse_prof(recs, sched, config, sep_frac, pc)
        for r, pr in zip(rows, prof_rows):
            r.update(pr)
        print(f"{os.path.basename(path)}: {len(recs)} PROF lines, separator plateau {plateau:.0f} us "
              f"(threshold {thresh:.0f})")
    return rows, bool(lines), bool(recs)


def aggregate(runs, cols):
    """One row per step over n runs: each numeric column becomes its median, plus <col>_min/<col>_max."""
    out = []
    for per_step in zip(*runs):
        row = {"step": per_step[0]["step"], "id": per_step[0]["id"], "runs": len(per_step)}
        for c in cols:
            if c in ("step", "id"):
                continue
            vals = [float(r[c]) for r in per_step if r.get(c) not in ("", None)]
            if not vals:
                row[c] = ""
                continue
            row[c] = round(statistics.median(vals), 3)
            row[c + "_min"] = round(min(vals), 3)
            row[c + "_max"] = round(max(vals), 3)
        out.append(row)
    return out


def write_rows(path, cols, rows):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols, lineterminator="\n", restval="")
        w.writeheader()
        w.writerows(rows)


def main():
    ap = argparse.ArgumentParser(description="Segment ESP32 serial logs of the benchmark into steps.")
    ap.add_argument("logs", nargs="+", help="one log per run of the same configuration")
    ap.add_argument("--config", choices=["single", "cpu", "ppu"], help="log format (default: auto-detect)")
    ap.add_argument("--out", help="CSV path (default bench/results/v0.9/esp32_<config>.csv)")
    ap.add_argument("--schedule", default=gen_schedule.SCHEDULE_JSON)
    ap.add_argument("--pc-csv", default=os.path.join(RESULTS, "pc_emu.csv"))
    ap.add_argument("--sep-frac", type=float, default=0.8,
                    help="separator threshold as a fraction of the plateau level (default 0.8)")
    args = ap.parse_args()

    config = args.config or detect_config(args.logs[0])
    if config is None:
        sys.exit("no FPS or PROF lines found in the log")
    sched = gen_schedule.load_schedule(args.schedule)
    pc = load_pc(args.pc_csv)
    runs = []
    for path in args.logs:
        rows, with_fps, with_prof = parse_one(path, config, sched, args.sep_frac, pc)
        runs.append(rows)
    cols = fields(config, with_fps, with_prof)

    out = args.out or os.path.join(RESULTS, f"esp32_{config}.csv")
    if len(runs) == 1:
        rows = runs[0]
        write_rows(out, cols, rows)
    else:
        long_rows = [dict(r, run=k + 1) for k, rs in enumerate(runs) for r in rs]
        write_rows(out.replace(".csv", "_runs.csv"), ["run"] + cols, long_rows)
        rows = aggregate(runs, cols)
        agg_cols = ["step", "id", "runs"]
        for c in cols[2:]:
            agg_cols += [c, c + "_min", c + "_max"]
        write_rows(out, agg_cols, rows)
        print(f"{len(runs)} runs: medians with min/max per step; every run in "
              f"{os.path.basename(out.replace('.csv', '_runs.csv'))}")

    for r in rows:
        txt = f"{r['step']:>2} {r['id']:<12}"
        if with_fps:
            txt += f" fps {r['fps_mean']:>6} emulate {r['emulate_us']:>9}"
        if with_prof and r.get("prof_lines"):
            key = "busy_us" if config == "ppu" else "work_us"
            txt += f"  | {key} {r.get(key, '')}"
            if len(runs) > 1:
                txt += f" [{r.get(key + '_min', '')}..{r.get(key + '_max', '')}]"
            txt += f"  rest {r['unaccounted_us']}"
        print(txt)
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
