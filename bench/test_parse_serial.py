#!/usr/bin/env python3
"""Self-test for parse_serial.py on synthetic ESP32 logs (no hardware needed).

    python bench/test_parse_serial.py

Simulates the firmware's emu_host_loop frame by frame for the whole schedule (boot menu, every
separator and step, the DONE screen, then the halted CPU), using pc_emu.csv's instructions/frame and
a simple ESP32 timing model, and prints the same once-per-second FPS lines the firmware does. Both
log formats (single, cpu) are generated, parsed, and every step's parsed emulate time is checked
against the model's steady-state value. A second pass generates measurement-build logs (PROF
lines) for all three boards -- single, cpu and ppu -- and checks the parsed per-phase times the same
way. Stdlib only.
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
FRAME_TARGET_US = 1000      # the benchmark lifts the frame-rate cap (sys_set_fps(1000))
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
        for _ in range(s["frames"]):
            yield i, pc[s["id"]] + load_us(s) * INSTR_PER_US, s["spr"], not static(s)   # a load is host time on the emulate line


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
    return {s["id"]: frame_model(config, pc[s["id"]] + load_us(s) * INSTR_PER_US, s["spr"], not static(s))[0]
            for s in sched["steps"]}


def load_us(s):
    """Model of one load step's per-frame pak read (both load kinds)."""
    size = s["load_ram"] or s["load_ppu"]
    return 31000 + size // 10 if size else 0        # v0.9: the pak is reopened on every load


def prof_frames(config, sched, pc):
    """Yield one dict of phase times (us) per guest frame for a PROF log, boot menu to halt."""
    static = lambda s: not (s["spr"] or s["tile"] or s["scroll"] or s["pal"] or s["text"])
    plan = [(None, 1500, 0, False, 0)] * 300
    sep_steady = sched["sep_burn"] * 24 + 145
    for i, s in enumerate(sched["steps"] + [None]):
        plan += [(None, 22000 if f == 0 else sep_steady, 0, f == 0, 0) for f in range(sched["sep_frames"])]
        if s is None:
            break
        plan += [(i, pc[s["id"]], s["spr"], not static(s), load_us(s))] * s["frames"]
    plan += [(None, 0, 0, False, 0)] * 400
    for _, instr, spr, changed, load in plan:
        vm = instr / INSTR_PER_US
        comp = compose_us(spr)
        if config == "single":
            ph = {"vm": vm, "compose": comp, "submit": comp + 40, "load": load}
            ph["sys"] = ph["submit"] + load
            ph.update(convert=CONVERT_US, cmp=300, push=PUSH_US if changed else 0)
            work = vm + ph["sys"] + CONVERT_US + 300 + ph["push"]
            ph["pushed"] = 1 if changed else 0
        else:
            ppu_busy = comp + 40 + CONVERT_US + PUSH_US
            xfer = 60
            wait = max(0.0, ppu_busy - (vm + xfer + load))
            if config == "cpu":
                ph = {"vm": vm, "wait": wait, "xfer": xfer, "submit": wait + xfer, "load": load}
                ph["sys"] = ph["submit"] + load
                work = vm + ph["sys"]
            else:
                ph = {"compose": comp, "recv": comp + 40, "convert": CONVERT_US, "push": PUSH_US, "pushed": 1}
                work = max(vm + xfer + load, ppu_busy)
        frame = max(FRAME_TARGET_US, work)
        if config == "ppu":
            ph["wait"] = frame - ppu_busy
        else:
            ph["idle"] = frame - work
        ph["frame"] = frame
        yield ph


def simulate_prof(config, sched, pc, seed):
    rng = random.Random(seed)
    out = []
    win = {"t0": 0, "n": 0, "sum": {}, "max": {}, "pushed": 0}
    now_us = 0
    fps_state = {"t0": 0, "pn": 0, "se": 0, "sp": 0}
    for ph in prof_frames(config, sched, pc):
        ph = {k: (int(v * rng.uniform(0.98, 1.02)) if k != "pushed" else v) for k, v in ph.items()}
        now_us += ph["frame"]
        now_ms = now_us // 1000
        if config != "ppu":                       # the normal FPS line, as in simulate()
            fps_state["pn"] += 1
            fps_state["se"] += ph["vm"] + ph["sys"]
            fps_state["sp"] += ph.get("convert", 0) + ph.get("cmp", 0) + ph.get("push", 0)
            if now_ms - fps_state["t0"] >= 1000:
                fps = fps_state["pn"] * 1000 // (now_ms - fps_state["t0"])
                e = fps_state["se"] // fps_state["pn"]
                if config == "single":
                    out.append(f"== FPS {fps} | emulate {e}, convert+push {fps_state['sp'] // fps_state['pn']} (us/frame) ==")
                else:
                    out.append(f"== FPS {fps} | emulate {e} us/frame ==")
                fps_state.update(t0=now_ms, pn=0, se=0, sp=0)
        win["n"] += 1
        win["pushed"] += ph.get("pushed", 0)
        for p in parse_serial.PHASES:
            v = ph.get(p, 0)
            win["sum"][p] = win["sum"].get(p, 0) + v
            win["max"][p] = max(win["max"].get(p, 0), v)
        if now_ms - win["t0"] >= 250:            # PROF_WINDOW_MS
            body = " ".join(f"{p}={win['sum'][p] // win['n']}/{win['max'][p]}" for p in parse_serial.PHASES)
            out.append(f"PROF n={win['n']} win={now_ms - win['t0']} {body} pushed={win['pushed']} bytes=0 msgs=0")
            win.update(t0=now_ms, n=0, sum={}, max={}, pushed=0)
    return "\n".join(out) + "\n"


def expected_prof(config, sched, pc):
    """Steady-state per-step value of the phase the check looks at (vm, or recv on the ppu board)."""
    key = "recv" if config == "ppu" else "vm"
    exp = {}
    frames = list(prof_frames(config, sched, pc))
    sep = sched["sep_frames"]
    f = 300
    for s in sched["steps"]:
        f += sep
        exp[s["id"]] = (key, frames[f + 5][key])
        f += s["frames"]
    return exp


def check_prof(tmp, sched, pc):
    failures = 0
    import csv
    for config in ("single", "cpu", "ppu"):
        log = os.path.join(tmp, f"synthetic_prof_{config}.log")
        with open(log, "w", encoding="utf-8") as f:
            f.write(simulate_prof(config, sched, pc, seed=11))
        out = os.path.join(tmp, f"esp32_prof_{config}.csv")
        r = subprocess.run([sys.executable, os.path.join(HERE, "parse_serial.py"), log,
                            "--config", config, "--out", out], capture_output=True, text=True)
        if r.returncode != 0:
            print(f"[{config} PROF] parse_serial failed:\n{r.stdout}{r.stderr}")
            failures += 1
            continue
        with open(out, newline="", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        bad = []
        for row, (sid, (key, want)) in zip(rows, expected_prof(config, sched, pc).items()):
            if not row.get("prof_lines") or int(row["prof_lines"]) < 1:
                bad.append(f"{sid}: no usable PROF lines")
                continue
            got = float(row[f"{key}_us"])
            if abs(got - want) > TOLERANCE * max(want, 200):
                bad.append(f"{sid}: {key} {got:.0f} us, model {want:.0f} us")
            if abs(float(row["unaccounted_us"])) > 0.05 * float(row["frame_us"]):
                bad.append(f"{sid}: phases leave {row['unaccounted_us']} us of the frame unaccounted")
        status = "PASS" if not bad and len(rows) == len(sched["steps"]) else "FAIL"
        print(f"[{config} PROF] {len(rows)} steps segmented, {status}")
        for b in bad[:10]:
            print("   ", b)
        failures += status == "FAIL"
    return failures


def check_multi_run(tmp, sched, pc):
    """Three cpu-board PROF logs with different noise must aggregate to per-step medians within 5%."""
    import csv
    logs = []
    for seed in (21, 22, 23):
        log = os.path.join(tmp, f"synthetic_multi_{seed}.log")
        with open(log, "w", encoding="utf-8") as f:
            f.write(simulate_prof("cpu", sched, pc, seed=seed))
        logs.append(log)
    out = os.path.join(tmp, "esp32_multi.csv")
    r = subprocess.run([sys.executable, os.path.join(HERE, "parse_serial.py"), *logs,
                        "--config", "cpu", "--out", out], capture_output=True, text=True)
    if r.returncode != 0:
        print(f"[multi-run] parse_serial failed:\n{r.stdout}{r.stderr}")
        return 1
    with open(out, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    bad = []
    for row, (sid, (key, want)) in zip(rows, expected_prof("cpu", sched, pc).items()):
        if row["runs"] != "3":
            bad.append(f"{sid}: runs={row['runs']}")
            continue
        got, lo, hi = float(row["vm_us"]), float(row["vm_us_min"]), float(row["vm_us_max"])
        if not lo <= got <= hi:
            bad.append(f"{sid}: median {got} outside [{lo}, {hi}]")
        if abs(got - want) > TOLERANCE * max(want, 200):
            bad.append(f"{sid}: vm median {got:.0f} us, model {want:.0f} us")
    runs_file = out.replace(".csv", "_runs.csv")
    status = "PASS" if not bad and len(rows) == len(sched["steps"]) and os.path.exists(runs_file) else "FAIL"
    print(f"[multi-run] 3 logs aggregated over {len(rows)} steps, {status}")
    for b in bad[:10]:
        print("   ", b)
    return status == "FAIL"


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
        failures += check_prof(tmp, sched, pc)
        failures += check_multi_run(tmp, sched, pc)
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
