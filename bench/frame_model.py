#!/usr/bin/env python3
"""Frame-time model: check how much of each measured frame the phases explain, and predict the frame
time of configurations that have not been measured yet.

    python bench/frame_model.py                       # bench/results/v0.9 -> frame_model.csv there
    python bench/frame_model.py --results DIR

Inputs: esp32_single.csv, esp32_cpu.csv, esp32_ppu.csv from parse_serial.py (medians over runs).

Model:
    single chip  T = vm + sys + convert + cmp + push          (the phases run one after another)
    two chips    T = max(cpu_busy, ppu_busy)                   (the boards run in parallel)
where sys includes the PPU compose (sys_ppu_submit runs it), cpu_busy = work - wait on the cpu board
and ppu_busy = frame - wait on the ppu board. A step "changes the screen" when the single chip pushes
in it (push > 1 ms); otherwise every frame of the step is identical.

Coverage: on the measured configurations the phases partition the frame, so the model error there
says how completely the phases are measured, not how well the model predicts.

Predictions (columns of frame_model.csv, all in us):
    single_d1     DMA push: on a changing frame the push overlaps the next frame's work,
                  T = max(vm + sys + convert + cmp, push); unchanged frames are as measured.
    single_d1_d3  D1 plus D3 (the PPU skips compose, convert and push when no value in its RAM
                  changed, which also removes the framebuffer compare): changing frames
                  T = max(vm + sys + convert, push); unchanged frames T = vm + sys - compose.
    two_d3        D3 on the ppu board: unchanged frames drop compose, convert and push from
                  ppu_busy; changing frames are as measured.
    two_d1a       DMA push on the ppu board (D1.a): the ppu board pushes every frame, and the push
                  overlaps the next frame's receive/compose/convert,
                  ppu_busy = max(ppu_busy - push, push).
    two_d1a_d3    D1.a plus D3: changing frames as two_d1a, unchanged frames as two_d3.
Stdlib only.
"""
import argparse
import csv
import os
import statistics

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_RESULTS = os.path.join(HERE, "results", "v0.9")
PUSH_THRESHOLD_US = 1000   # a step with less push time than this never pushes (unchanged screen)
TIE_US = 200.0             # predictions closer than this count as equal (the phases' unexplained part)
FIELDS = ["step", "id", "screen", "single", "single_model", "two", "two_model",
          "single_d1", "single_d1_d3", "two_d3", "two_d1a", "two_d1a_d3"]


def read(results, name):
    with open(os.path.join(results, name), newline="", encoding="utf-8") as f:
        return {r["id"]: r for r in csv.DictReader(f)}


def num(row, key):
    v = row.get(key, "")
    return float(v) if v not in ("", None) else 0.0


def model_step(s, c, p):
    vm, sys_, conv = num(s, "vm_us"), num(s, "sys_us"), num(s, "convert_us")
    cmp_, push, comp = num(s, "cmp_us"), num(s, "push_us"), num(s, "compose_us")
    changes = push > PUSH_THRESHOLD_US
    cpu_busy = num(c, "work_us") - num(c, "wait_us")
    ppu_busy = num(p, "busy_us")
    ppu_static = ppu_busy - num(p, "compose_us") - num(p, "convert_us") - num(p, "push_us")
    ppu_dma = max(ppu_busy - num(p, "push_us"), num(p, "push_us"))
    return {
        "screen": "changes" if changes else "static",
        "single": num(s, "work_us"),
        "single_model": vm + sys_ + conv + cmp_ + push,
        "two": num(c, "work_us"),
        "two_model": max(cpu_busy, ppu_busy),
        "single_d1": max(vm + sys_ + conv + cmp_, push) if changes else vm + sys_ + conv + cmp_,
        "single_d1_d3": max(vm + sys_ + conv, push) if changes else vm + sys_ - comp,
        "two_d3": max(cpu_busy, ppu_busy if changes else ppu_static),
        "two_d1a": max(cpu_busy, ppu_dma),
        "two_d1a_d3": max(cpu_busy, ppu_dma if changes else ppu_static),
    }


def pct_err(model, measured):
    return abs(model - measured) / measured * 100


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--results", default=DEFAULT_RESULTS, help="directory with esp32_*.csv")
    args = ap.parse_args()
    single = read(args.results, "esp32_single.csv")
    cpu = read(args.results, "esp32_cpu.csv")
    ppu = read(args.results, "esp32_ppu.csv")

    rows = []
    for sid, s in single.items():
        r = {"step": s["step"], "id": sid, **model_step(s, cpu[sid], ppu[sid])}
        rows.append(r)

    out = os.path.join(args.results, "frame_model.csv")
    with open(out, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        for r in rows:
            w.writerow({k: (f"{v:.1f}" if isinstance(v, float) else v) for k, v in r.items()})

    for cfg in ("single", "two"):
        errs = [pct_err(r[cfg + "_model"], r[cfg]) for r in rows]
        gaps = [r[cfg] - r[cfg + "_model"] for r in rows]
        print(f"{cfg:6} coverage: mean error {statistics.mean(errs):.2f}%, max {max(errs):.2f}%, "
              f"largest unexplained {max(gaps):.0f} us")
    faster = [r["id"] for r in rows if r["single"] < r["two"]]
    print(f"measured: single faster in {len(faster)}/{len(rows)} steps ({', '.join(faster)})")
    for other in ("two_d3", "two_d1a_d3"):
        diff = [r[other] - r["single_d1_d3"] for r in rows]
        tie = sum(abs(d) <= TIE_US for d in diff)
        single_wins = sum(d > TIE_US for d in diff)
        print(f"predicted single D1+D3 vs {other}: single faster {single_wins}, two faster "
              f"{len(rows) - tie - single_wins}, within {TIE_US:.0f} us {tie}")
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
