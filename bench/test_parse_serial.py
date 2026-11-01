#!/usr/bin/env python3
"""Self-test for parse_serial.py on synthetic ESP32 logs (no hardware needed).

    python bench/test_parse_serial.py

Simulates the firmware's emu_host_loop frame by frame for the whole schedule (boot menu, every
separator and step, the DONE screen, then the halted CPU), using pc_emu.csv's instructions/frame and
a simple ESP32 timing model, and prints the same once-per-second FPS lines the firmware does. Both
log formats (single, cpu) are generated, parsed, and every step's parsed emulate time is checked
against the model's steady-state value. Stdlib only.
"""
import os
import random
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import gen_schedule  # noqa: E402
import parse_serial  # noqa: E402

INSTR_PER_US = 1.9          # ~1.9 M instr/s
CONVERT_US = 780
PUSH_US = 9350
FRAME_TARGET_US = 16000
TOLERANCE = 0.05


def compose_us(spr):
    return 530 + 15 * spr


def frame_model(config, instr, spr, changed):
    """(emulate_us, convert_push_us) for one frame."""
    logic = instr / INSTR_PER_US + compose_us(spr)
    if config == "single":
        return logic, CONVERT_US + (PUSH_US if changed else 0)
    ppu_busy = compose_us(spr) + CONVERT_US + PUSH_US     # the PPU chip pushes every frame
    return max(logic, ppu_busy), None


def frames_of(sched, pc):
    """Yield (step_index or None, instr, spr, changed) for every guest frame of the run."""
    sep_steady = sched["sep_burn"] * 24 + 145
    static = lambda s: not (s["spr"] or s["tile"] or s["scroll"] or s["pal"] or s["text"])
    for i, s in enumerate(sched["steps"] + [None]):
        for f in range(sched["sep_frames"]):
            yield None, (22000 if f == 0 else sep_steady), 0, f == 0
        if s is None:
            return
        for _ in range(sched["step_frames"]):
            yield i, pc[s["id"]], s["spr"], not static(s)


def simulate(config, sched, pc, seed):
    rng = random.Random(seed)
    out = ["build_rom_list: 6 ROM(s) found in LittleFS"]
    now_us = 0
    state = {"t0": 0, "pn": 0, "se": 0, "sp": 0}

    def frame(emu, cp):
        nonlocal now_us
        emu = int(emu * rng.uniform(0.98, 1.02))
        cp = int(cp * rng.uniform(0.98, 1.02)) if cp is not None else 0
        now_us += max(FRAME_TARGET_US, emu + cp)
        state["pn"] += 1
        state["se"] += emu
        state["sp"] += cp
        now_ms = now_us // 1000
        if now_ms - state["t0"] >= 1000:
            fps = state["pn"] * 1000 // (now_ms - state["t0"])
            e = state["se"] // state["pn"]
            if config == "single":
                out.append(f"== FPS {fps} | emulate {e}, convert+push {state['sp'] // state['pn']} (us/frame) ==")
            else:
                out.append(f"== FPS {fps} | emulate {e} us/frame ==")
            state.update(t0=now_ms, pn=0, se=0, sp=0)

    for _ in range(300):                      # boot menu, mostly static
        frame(*frame_model(config, 1500, 0, False))
    out.append("Game loading: /bench.rom")
    out.append("Game loaded successfully!")
    for _, instr, spr, changed in frames_of(sched, pc):
        frame(*frame_model(config, instr, spr, changed))
    for _ in range(400):                      # CPU halted on the DONE screen
        frame(*frame_model(config, 0, 0, False))
    return "\n".join(out) + "\n"


def expected(config, sched, pc):
    static = lambda s: not (s["spr"] or s["tile"] or s["scroll"] or s["pal"] or s["text"])
    return {s["id"]: frame_model(config, pc[s["id"]], s["spr"], not static(s))[0] for s in sched["steps"]}


def main():
    sched = gen_schedule.load_schedule()
    pc = parse_serial.load_pc(os.path.join(parse_serial.RESULTS, "pc_emu.csv"))
    if not pc:
        sys.exit("run bench/run_pc.py first (needs bench/results/v0.9/pc_emu.csv)")
    failures = 0
    with tempfile.TemporaryDirectory() as tmp:
        for config in ("single", "cpu"):
            log = os.path.join(tmp, f"synthetic_{config}.log")
            with open(log, "w", encoding="utf-8") as f:
                f.write(simulate(config, sched, pc, seed=7))
            out = os.path.join(tmp, f"esp32_{config}.csv")
            r = subprocess.run([sys.executable, os.path.join(HERE, "parse_serial.py"), log,
                                "--config", config, "--out", out], capture_output=True, text=True)
            if r.returncode != 0:
                print(f"[{config}] parse_serial failed:\n{r.stdout}{r.stderr}")
                failures += 1
                continue
            exp = expected(config, sched, pc)
            import csv
            with open(out, newline="", encoding="utf-8") as f:
                rows = list(csv.DictReader(f))
            bad = []
            for row in rows:
                if int(row["lines_used"]) < 1:
                    bad.append(f"{row['id']}: no usable lines")
                    continue
                got, want = float(row["emulate_us"]), exp[row["id"]]
                if abs(got - want) > TOLERANCE * want:
                    bad.append(f"{row['id']}: emulate {got:.0f} us, model {want:.0f} us")
            status = "PASS" if not bad and len(rows) == len(sched["steps"]) else "FAIL"
            print(f"[{config}] {len(rows)} steps segmented, {status}")
            for b in bad:
                print("   ", b)
            failures += status == "FAIL"
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
