#!/usr/bin/env python3
"""Draw the benchmark's figures from its result CSVs.

    python bench/plot.py                          # bench/results/v0.9 -> bench/results/v0.9/figures
    python bench/plot.py --results bench/results/v0.9 --out somewhere/

Every figure is drawn only from the CSVs in --results, so anyone with the repository regenerates the
same figures with one command. Figures whose input CSV is missing are skipped. Each figure is written
as PNG (300 dpi, for documents) and SVG (vector). Style: SciencePlots ("science" + "no-latex"), so no
LaTeX installation is needed.

Inputs (all optional): pc_emu.csv, pc_games.csv, opcodes.csv, rom_sizes.csv from run_pc.py, and
esp32_single.csv / esp32_cpu.csv / esp32_ppu.csv from parse_serial.py. When parse_serial aggregated
several runs, the error bars show the min..max over the runs and the bar is the median.

Needs matplotlib and SciencePlots (pip install matplotlib SciencePlots).
"""
import argparse
import csv
import math
import os
import sys

try:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import scienceplots  # noqa: F401  (registers the "science" styles)
except ImportError as e:
    sys.exit(f"{e}: pip install matplotlib SciencePlots")

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_RESULTS = os.path.join(HERE, "results", "v0.9")
BUDGET_60FPS = 1_900_000 // 60                     # instr/frame, as in run_pc.py
# Paul Tol's colorblind-safe "muted" scheme: 9 distinct colors for categorical series (opcodes).
CATEGORY_COLORS = ["#332288", "#88CCEE", "#44AA99", "#117733", "#999933", "#DDCC77", "#CC6677",
                   "#882255", "#AA4499"]
PHASE_COLORS = {                                   # one fixed color per phase across every figure
    "vm": "#0C5DA5", "decode": "#00B945", "compose": "#FF9500", "load": "#845B97",
    "convert": "#FF2C00", "cmp": "#9e9e9e", "push": "#474747", "wait": "#d9d9d9",
    "xfer": "#00B945", "other": "#c7a26b",
}


def read(results, name):
    path = os.path.join(results, name)
    if not os.path.exists(path):
        return None
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def num(row, key):
    v = row.get(key, "")
    return float(v) if v not in ("", None) else 0.0


def err(row, key):
    """(lower, upper) error-bar lengths from <key>_min/<key>_max, or (0, 0) for a single run."""
    if row.get(key + "_min", "") in ("", None):
        return 0.0, 0.0
    v = num(row, key)
    return max(0.0, v - num(row, key + "_min")), max(0.0, num(row, key + "_max") - v)


def save(fig, out, name):
    os.makedirs(out, exist_ok=True)
    for ext in ("png", "svg"):
        fig.savefig(os.path.join(out, f"{name}.{ext}"), dpi=300, bbox_inches="tight",
                    metadata={"Software": None} if ext == "png" else {"Date": None, "Creator": None})
    plt.close(fig)
    print(f"wrote {name}.png / .svg")


def two_chip_frame(cpu, ppu):
    """Two chips run in parallel: a frame takes as long as the busier chip."""
    return max(num(cpu, "work_us"), num(ppu, "busy_us"))


WIDE = (7.2, 2.2)                                  # page-width figures with one bar per step


def step_axis(ax, ids):
    """One x tick per step, labels vertical, a thin line between step groups (SPR_*, TILE_*, ...)."""
    ax.set_xticks(range(len(ids)))
    ax.set_xticklabels(ids, rotation=90, fontsize=5.5)
    ax.set_xlim(-0.7, len(ids) - 0.3)
    ax.tick_params(axis="x", which="both", top=False, bottom=False)
    groups = [s.split("_")[0] for s in ids]
    for i in range(1, len(ids)):
        if groups[i] != groups[i - 1]:
            ax.axvline(i - 0.5, color="#bdbdbd", linewidth=0.5, zorder=0)


def fig_single_vs_two(single, cpu, ppu, out):
    ids = [r["id"] for r in single]
    s_ms = [num(r, "work_us") / 1000 for r in single]
    s_err = [[e / 1000 for e in err(r, "work_us")] for r in single]
    t_ms = [two_chip_frame(c, p) / 1000 for c, p in zip(cpu, ppu)]
    t_err = [[e / 1000 for e in err(c, "work_us")] for c in cpu]
    fig, ax = plt.subplots(figsize=WIDE)
    x = range(len(ids))
    w = 0.4
    ax.bar([i - w / 2 for i in x], s_ms, w, yerr=list(zip(*s_err)), label="Tek çip", color="#0C5DA5")
    ax.bar([i + w / 2 for i in x], t_ms, w, yerr=list(zip(*t_err)), label="Çift çip", color="#FF9500")
    ax.axhline(1000 / 60, color="#474747", linestyle="--", linewidth=0.8, label="60 kare/sn (16,7 ms)")
    step_axis(ax, ids)
    ax.set_ylabel("Kare süresi (ms)")
    ax.legend(loc="upper left", fontsize=6, ncol=3, frameon=False)
    save(fig, out, "work_time_single_vs_two")


def fig_phases(rows, phases, title_key, out, name, ylabel):
    """Stacked per-step phase breakdown (ms); the y range leaves room for the legend above the bars."""
    ids = [r["id"] for r in rows]
    fig, ax = plt.subplots(figsize=WIDE)
    bottom = [0.0] * len(rows)
    for label, values in phases(rows):
        vals = [v / 1000 for v in values]
        ax.bar(range(len(ids)), vals, 0.75, bottom=bottom, label=label,
               color=PHASE_COLORS.get(title_key(label), None))
        bottom = [a + b for a, b in zip(bottom, vals)]
    step_axis(ax, ids)
    ax.set_ylabel(ylabel)
    ax.set_ylim(0, math.ceil(max(bottom) * 1.2 / 10) * 10)
    ax.legend(loc="upper left", fontsize=6, ncol=4, frameon=False)
    save(fig, out, name)


def single_phases(rows):
    vm = [num(r, "vm_us") for r in rows]
    compose = [num(r, "compose_us") for r in rows]
    decode = [num(r, "decode_us") for r in rows]
    load = [num(r, "load_us") + num(r, "dma_us") for r in rows]
    other = [max(0.0, num(r, "sys_us") - num(r, "submit_us") - num(r, "load_us") - num(r, "dma_us"))
             for r in rows]
    return [("vm", vm), ("decode", decode), ("compose", compose), ("load", load), ("other", other),
            ("convert", [num(r, "convert_us") for r in rows]), ("cmp", [num(r, "cmp_us") for r in rows]),
            ("push", [num(r, "push_us") for r in rows])]


def ppu_phases(rows):
    return [("decode", [num(r, "decode_us") for r in rows]), ("compose", [num(r, "compose_us") for r in rows]),
            ("convert", [num(r, "convert_us") for r in rows]), ("push", [num(r, "push_us") for r in rows]),
            ("wait", [num(r, "wait_us") for r in rows])]


PHASE_LABELS = {"vm": "Sanal işlemci", "decode": "Komut çözme", "compose": "Kare oluşturma",
                "load": "Varlık yükleme", "other": "Diğer sistem çağrıları", "convert": "Renk dönüşümü",
                "cmp": "Değişiklik kontrolü", "push": "Ekrana aktarım", "wait": "Bekleme (boşta)"}


def labelled(phases):
    def f(rows):
        return [(PHASE_LABELS[k], v) for k, v in phases(rows)]
    return f


def key_of(label):
    return next(k for k, v in PHASE_LABELS.items() if v == label)


def fig_instr(pc, out):
    ids = [r["id"] for r in pc]
    vals = [num(r, "instr_per_frame") / 1000 for r in pc]
    fig, ax = plt.subplots(figsize=(7, 9))
    ax.barh(range(len(ids)), vals, color="#0C5DA5")
    ax.axvline(BUDGET_60FPS / 1000, color="#FF2C00", linestyle="--", linewidth=0.8,
               label=f"60 kare/sn bütçesi (~{BUDGET_60FPS // 1000} bin)")
    ax.set_yticks(range(len(ids)))
    ax.set_yticklabels(ids, fontsize=6)
    ax.invert_yaxis()
    ax.set_xlabel("Kare başına komut (bin)")
    ax.legend(loc="lower right", fontsize=7)
    save(fig, out, "instr_per_frame")


def fig_opcode_mix(ops, out, top=8):
    scopes = sorted({r["scope"] for r in ops if r["scope"].startswith("game:")})
    if not scopes:
        return
    totals = {}
    for r in ops:
        if r["kind"] == "op" and r["scope"] in scopes:
            totals[r["first"]] = totals.get(r["first"], 0.0) + float(r["share_pct"])
    names = [k for k, _ in sorted(totals.items(), key=lambda t: -t[1])[:top]]
    fig, ax = plt.subplots(figsize=(6, 2.6))
    left = [0.0] * len(scopes)
    palette = CATEGORY_COLORS
    for k, name in enumerate(names + ["Diğer"]):
        vals = []
        for sc in scopes:
            share = {r["first"]: float(r["share_pct"]) for r in ops if r["scope"] == sc and r["kind"] == "op"}
            vals.append(share.get(name, 0.0) if name != "Diğer"
                        else 100.0 - sum(share.get(n, 0.0) for n in names))
        ax.barh(range(len(scopes)), vals, left=left, label=name,
                color=palette[k % len(palette)] if name != "Diğer" else "#d9d9d9")
        left = [a + b for a, b in zip(left, vals)]
    ax.set_yticks(range(len(scopes)))
    ax.set_yticklabels([s.split(":", 1)[1] for s in scopes])
    ax.set_xlabel("Çalıştırılan komutların payı (%)")
    ax.set_xlim(0, 100)
    ax.legend(ncol=5, fontsize=6, loc="upper center", bbox_to_anchor=(0.5, -0.32))
    save(fig, out, "opcode_mix_games")


def fig_kernel_throughput(cpu, out):
    rows = [r for r in cpu if r["id"].startswith("K_") and r.get("mips_vm", "") not in ("", None)]
    if not rows:
        return
    ids = [r["id"] for r in rows]
    vals = [num(r, "mips_vm") for r in rows]
    errs = [err(r, "mips_vm") for r in rows]
    fig, ax = plt.subplots(figsize=(6, 3))
    ax.bar(range(len(ids)), vals, yerr=list(zip(*errs)), color="#0C5DA5")
    ax.set_xticks(range(len(ids)))
    ax.set_xticklabels(ids, rotation=60, ha="right", fontsize=7)
    ax.set_ylabel("Milyon komut / sn")
    save(fig, out, "vm_throughput_kernels")


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--results", default=DEFAULT_RESULTS, help="directory with the result CSVs")
    ap.add_argument("--out", help="figure directory (default <results>/figures)")
    args = ap.parse_args()
    out = args.out or os.path.join(args.results, "figures")
    plt.style.use(["science", "no-latex"])
    plt.rcParams.update({"svg.hashsalt": "emu16", "font.size": 8})

    pc = read(args.results, "pc_emu.csv")
    ops = read(args.results, "opcodes.csv")
    single = read(args.results, "esp32_single.csv")
    cpu = read(args.results, "esp32_cpu.csv")
    ppu = read(args.results, "esp32_ppu.csv")

    if pc:
        fig_instr(pc, out)
    if ops:
        fig_opcode_mix(ops, out)
    if single and cpu and ppu:
        fig_single_vs_two(single, cpu, ppu, out)
    if single:
        fig_phases(single, labelled(single_phases), key_of, out, "phases_single", "Kare süresi (ms)")
    if ppu:
        fig_phases(ppu, labelled(ppu_phases), key_of, out, "phases_ppu",
                   "Kare başına süre (ms)")  # includes the idle wait
    if cpu:
        fig_kernel_throughput(cpu, out)


if __name__ == "__main__":
    main()
