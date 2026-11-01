#!/usr/bin/env python3
"""Turn a saved ESP32 serial log of one benchmark run into a per-step CSV.

    python bench/parse_serial.py esp32_single.log --config single
    python bench/parse_serial.py esp32_cpu.log    --config cpu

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


def detect_config(path):
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        text = f.read()
    if RE_SINGLE.search(text):
        return "single"
    if RE_CPU.search(text):
        return "cpu"
    return None


def find_plateaus(lines, sep_frac):
    """Index runs [(start, end_exclusive)] of separator lines, and the threshold used."""
    emus = [l[1] for l in lines]
    top = max(emus)
    plateau = statistics.median([e for e in emus if e >= 0.9 * top])
    thresh = sep_frac * plateau
    runs = []
    i = 0
    while i < len(lines):
        if emus[i] >= thresh:
            j = i
            while j < len(lines) and emus[j] >= thresh:
                j += 1
            runs.append((i, j))
            i = j
        else:
            i += 1
    return runs, thresh, plateau


def segment(lines, sched, sep_frac):
    steps = sched["steps"]
    runs, thresh, plateau = find_plateaus(lines, sep_frac)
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
    segs, thresh, plateau = segment(lines, sched, sep_frac)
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


def fields(config):
    f = ["step", "id", "lines_total", "lines_used", "fps_mean", "fps_min", "fps_max", "emulate_us"]
    if config == "single":
        f += ["convert_push_us", "frame_work_us"]
    return f + ["pc_instr_per_frame", "mips_eff"]


def main():
    ap = argparse.ArgumentParser(description="Segment an ESP32 serial log of the benchmark into steps.")
    ap.add_argument("log")
    ap.add_argument("--config", choices=["single", "cpu"], help="log format (default: auto-detect)")
    ap.add_argument("--out", help="CSV path (default bench/results/v0.9/esp32_<config>.csv)")
    ap.add_argument("--schedule", default=gen_schedule.SCHEDULE_JSON)
    ap.add_argument("--pc-csv", default=os.path.join(RESULTS, "pc_emu.csv"))
    ap.add_argument("--sep-frac", type=float, default=0.8,
                    help="separator threshold as a fraction of the plateau emulate time (default 0.8)")
    args = ap.parse_args()

    config = args.config or detect_config(args.log)
    if config is None:
        sys.exit("no FPS lines found in the log")
    sched = gen_schedule.load_schedule(args.schedule)
    lines = read_lines(args.log, config)
    if not lines:
        sys.exit(f"no '{config}' FPS lines found in the log")
    rows, thresh, plateau = analyse(lines, sched, config, args.sep_frac, load_pc(args.pc_csv))

    out = args.out or os.path.join(RESULTS, f"esp32_{config}.csv")
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    with open(out, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields(config), lineterminator="\n")
        w.writeheader()
        w.writerows(rows)

    print(f"{config}: {len(lines)} FPS lines, separator plateau {plateau:.0f} us/frame "
          f"(threshold {thresh:.0f})")
    for r in rows:
        warn = "  (no usable lines)" if r["lines_used"] == 0 else ""
        extra = f" push {r['convert_push_us']:>8}" if config == "single" else ""
        print(f"{r['step']:>2} {r['id']:<10} fps {r['fps_mean']:>5} emulate {r['emulate_us']:>8}{extra}"
              f"  [{r['lines_used']}/{r['lines_total']} lines]{warn}")
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
