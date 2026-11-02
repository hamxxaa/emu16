#!/usr/bin/env python3
"""Turn bench/schedule.json into bench/schedule.gen.txt (const arrays bench.txt includes) and
validate every step against the PPU limits: the per-frame command stream must fit the 2048-byte
command buffer, OAM holds at most 64 sprites, and each axis must map onto one well-formed command.
Also writes the raw blobs + manifest for bench.pak (the load axes' assets; see write_pak_sources).

    python bench/gen_schedule.py            # validate + write bench/schedule.gen.txt
    python bench/gen_schedule.py --check    # validate only, print the per-step byte table

Stdlib only. run_pc.py and parse_serial.py import load_schedule() from here, so the ROM and the
analysis always agree on the step order.
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SCHEDULE_JSON = os.path.join(HERE, "schedule.json")
GEN_TXT = os.path.join(HERE, "schedule.gen.txt")
LAYOUT_PAD_TXT = os.path.join(HERE, "layout_pad.gen.txt")

CMD_BUF_BYTES = 2048      # ppu_cmd[2048] in lib/ppu.lib == the PPU's inbound buffer
OAM_MAX = 64
TILEMAP_W, TILEMAP_H = 32, 32
TEXT_W, TEXT_H = 20, 16
LABEL_BYTES = 20          # fixed-size NUL-padded label slot per step (one text-plane row)
AXES = ("spr", "tile", "scroll", "pal", "text", "cpu")
# Load axes: bytes read from bench.pak every measured frame. load_ram = sys_asset_load into CPU
# memory, load_ppu = sys_ppu_dma into unused PPU pattern slots. Optional in schedule.json (default 0).
LOAD_AXES = ("load_ram", "load_ppu")
LOAD_SIZES = (256, 1024, 4096)    # one raw pak asset per size; asset id = index here
# CPU kernels (bench/kernels.txt): "kern" names one, "kern_reps" is repetitions per frame. Optional in
# schedule.json. The kernel id run_kernel() dispatches on is the index here + 1.
KERNELS = ("LOOP", "NEST", "CALL", "RECUR", "SW_DENSE", "SW_SPARSE", "SW_SMALL",
           "MATH", "MEM", "BRANCH", "SORT", "AABB")


class ScheduleError(Exception):
    pass


def tile_shape(n):
    """TM_EDIT rectangle (w, h) that bench.txt uses for n tiles per frame."""
    if n <= TILEMAP_W:
        return n, 1
    if n % TILEMAP_W:
        raise ScheduleError(f"tile={n}: above {TILEMAP_W} it must be a multiple of {TILEMAP_W}")
    return TILEMAP_W, n // TILEMAP_W


def text_shape(n):
    """TEXT rectangle (w, h) that bench.txt uses for n text cells per frame."""
    if n <= TEXT_W:
        return n, 1
    if n % TEXT_W:
        raise ScheduleError(f"text={n}: above {TEXT_W} it must be a multiple of {TEXT_W}")
    return TEXT_W, n // TEXT_W


def step_cmd_bytes(s):
    """Bytes of one measured frame's command stream, matching bench.txt's emit order."""
    n = 0
    if s["scroll"]:
        n += 2 * 4                       # SET_REG scroll_x + SET_REG scroll_y
    if s["tile"]:
        n += 5 + s["tile"]               # TM_EDIT [x,y,w,h] + w*h ids
    if s["pal"]:
        n += 3 + 2 * s["pal"]            # PAL [first,count] + count*rgb565
    if s["text"]:
        n += 5 + 3 * s["text"]           # TEXT [x,y,w,h] + w*h*{glyph,fg,bg}
    n += 2 + 6 * s["spr"]                # OAM [count] + count*6 (always emitted by ppu_present)
    n += 1                               # PRESENT
    return n


def label_of(index, s):
    return f"{index:02d} {s['id']}"


def sep_cmd_bytes(label):
    """Bytes of a separator's first frame: clear the text plane, draw the label, empty OAM."""
    return (5 + 3 * TEXT_W * TEXT_H) + (5 + 3 * len(label)) + 2 + 1


def validate(sched):
    for key in ("sep_frames", "step_frames", "sep_burn", "steps"):
        if key not in sched:
            raise ScheduleError(f"missing key: {key}")
    steps = sched["steps"]
    if not steps:
        raise ScheduleError("no steps")
    for s in steps:
        for a in LOAD_AXES:
            s.setdefault(a, 0)
        s.setdefault("kern", "")
        s.setdefault("kern_reps", 0)
        s.setdefault("frames", sched.get("step_frames", 0))
    if any(steps[0][a] for a in AXES + LOAD_AXES) or steps[0]["kern"]:
        raise ScheduleError("step 0 must be the idle step (all axes 0)")
    if not (0 < sched["sep_frames"] < 32768 and 0 < sched["step_frames"] < 32768):
        raise ScheduleError("frame counts must fit a positive 16-bit int")
    if not 0 <= sched["sep_burn"] < 32768:
        raise ScheduleError("sep_burn out of range")
    ids = set()
    for i, s in enumerate(steps):
        for a in AXES:
            if not isinstance(s.get(a), int) or s[a] < 0:
                raise ScheduleError(f"step {i} ({s.get('id')}): axis {a} must be a non-negative int")
        if s["id"] in ids:
            raise ScheduleError(f"duplicate step id {s['id']}")
        ids.add(s["id"])
        if s["spr"] > OAM_MAX:
            raise ScheduleError(f"step {i} ({s['id']}): spr={s['spr']} > OAM max {OAM_MAX}")
        w, h = tile_shape(s["tile"])
        if h > TILEMAP_H:
            raise ScheduleError(f"step {i} ({s['id']}): tile={s['tile']} exceeds the 32x32 tilemap")
        w, h = text_shape(s["text"])
        if h > TEXT_H:
            raise ScheduleError(f"step {i} ({s['id']}): text={s['text']} exceeds the 20x16 text plane")
        if s["pal"] > 255:
            raise ScheduleError(f"step {i} ({s['id']}): pal={s['pal']} > 255 (entries 1..255)")
        if s["scroll"] > 255:
            raise ScheduleError(f"step {i} ({s['id']}): scroll={s['scroll']} too large")
        for a in LOAD_AXES:
            if s[a] and s[a] not in LOAD_SIZES:
                raise ScheduleError(f"step {i} ({s['id']}): {a}={s[a]} must be 0 or one of {LOAD_SIZES}")
        if s["kern"] and s["kern"] not in KERNELS:
            raise ScheduleError(f"step {i} ({s['id']}): unknown kern {s['kern']!r} (one of {KERNELS})")
        if bool(s["kern"]) != (s["kern_reps"] > 0) or not 0 <= s["kern_reps"] < 32768:
            raise ScheduleError(f"step {i} ({s['id']}): kern and a positive kern_reps go together")
        if not 0 < s["frames"] < 32768:
            raise ScheduleError(f"step {i} ({s['id']}): frames={s['frames']} must fit a positive 16-bit int")
        if s["cpu"] >= 32768:
            raise ScheduleError(f"step {i} ({s['id']}): cpu={s['cpu']} out of range")
        nb = step_cmd_bytes(s)
        if nb > CMD_BUF_BYTES:
            raise ScheduleError(f"step {i} ({s['id']}): {nb} command bytes/frame > {CMD_BUF_BYTES}")
        label = label_of(i, s)
        if len(label) >= LABEL_BYTES:
            raise ScheduleError(f"step {i}: label '{label}' longer than {LABEL_BYTES - 1} chars")
        if sep_cmd_bytes(label) > CMD_BUF_BYTES:
            raise ScheduleError(f"step {i}: separator frame exceeds {CMD_BUF_BYTES} bytes")
        if not all(32 <= ord(c) < 96 for c in label):
            raise ScheduleError(f"step {i}: label '{label}' must be uppercase ASCII")
    if sep_cmd_bytes("DONE") > CMD_BUF_BYTES:
        raise ScheduleError("final separator exceeds the command buffer")


def load_schedule(path=SCHEDULE_JSON):
    with open(path, "r", encoding="utf-8") as f:
        sched = json.load(f)
    validate(sched)
    return sched


def boundaries(sched):
    """Per step: (measured_start_frame, measured_end_frame) in guest frames from boot. Each step is
    SEP_FRAMES of separator then its own `frames` measured; a final SEP_FRAMES 'DONE' separator follows."""
    out = []
    f = 0
    for s in sched["steps"]:
        f += sched["sep_frames"]
        out.append((f, f + s["frames"]))
        f += s["frames"]
    return out


def total_frames(sched):
    return sum(sched["sep_frames"] + s["frames"] for s in sched["steps"]) + sched["sep_frames"]


def _int_array(name, values):
    body = ", ".join(str(v) for v in values)
    return f"    var int {name}[{len(values)}] = {{ {body} }};\n"


def render(sched):
    steps = sched["steps"]
    n = len(steps)
    out = []
    out.append("// GENERATED by bench/gen_schedule.py from bench/schedule.json -- do not edit by hand.\n")
    out.append("{\n")
    out.append(f"    const N_STEPS     = {n};\n")
    out.append(f"    const SEP_FRAMES  = {sched['sep_frames']};\n")
    out.append(f"    const STEP_FRAMES = {sched['step_frames']};\n")
    out.append(f"    const SEP_BURN    = {sched['sep_burn']};\n")
    out.append(f"    const LABEL_BYTES = {LABEL_BYTES};\n")
    for a in AXES:
        out.append(_int_array(f"st_{a}", [s[a] for s in steps]))
    for a in LOAD_AXES:                  # pak asset id + 1 (0 = no load this step)
        out.append(_int_array(f"st_{a}", [LOAD_SIZES.index(s[a]) + 1 if s[a] else 0 for s in steps]))
    out.append(_int_array("st_kern", [KERNELS.index(s["kern"]) + 1 if s["kern"] else 0 for s in steps]))
    out.append(_int_array("st_kern_reps", [s["kern_reps"] for s in steps]))
    out.append(_int_array("st_frames", [s["frames"] for s in steps]))
    out.append(_int_array("st_tile_w", [tile_shape(s["tile"])[0] for s in steps]))
    out.append(_int_array("st_tile_h", [tile_shape(s["tile"])[1] for s in steps]))
    out.append(_int_array("st_text_w", [text_shape(s["text"])[0] for s in steps]))
    out.append(_int_array("st_text_h", [text_shape(s["text"])[1] for s in steps]))
    label_bytes = []
    for i, s in enumerate(steps):
        lab = label_of(i, s).encode("ascii")
        label_bytes.extend(lab + b"\0" * (LABEL_BYTES - len(lab)))
    out.append(f"    var byte st_label[{len(label_bytes)}] = {{\n")
    for i in range(0, len(label_bytes), LABEL_BYTES):
        out.append("        " + ", ".join(str(b) for b in label_bytes[i:i + LABEL_BYTES]) + ",\n")
    out[-1] = out[-1].rstrip(",\n") + "\n"
    out.append("    };\n")
    out.append("}\n")
    return "".join(out)


def pak_blob(index):
    """Deterministic bytes of load asset `index` (LOAD_SIZES[index] long)."""
    return bytes((i * 31 + index * 7) & 0xFF for i in range(LOAD_SIZES[index]))


def write_pak_sources(out_dir):
    """Write the load assets as raw blobs plus a tools/pack_assets.py manifest; returns its path."""
    os.makedirs(out_dir, exist_ok=True)
    lines = ["# GENERATED by bench/gen_schedule.py -- the benchmark's load-axis assets (raw).\n"]
    for k, size in enumerate(LOAD_SIZES):
        name = f"load_{size}"
        with open(os.path.join(out_dir, name + ".bin"), "wb") as f:
            f.write(pak_blob(k))
        lines.append(f"{name} raw 0 0 {name}.bin\n")
    manifest = os.path.join(out_dir, "bench.manifest")
    with open(manifest, "w", encoding="utf-8", newline="\n") as f:
        f.writelines(lines)
    return manifest


def write_layout_pad(pad, out_path=LAYOUT_PAD_TXT):
    """Write layout_pad.gen.txt: `pad` bytes of padding declared before every other global (0 = none)."""
    body = f"    var byte layout_pad[{pad}];\n" if pad else "    const LAYOUT_PAD = 0;\n"
    with open(out_path, "w", encoding="utf-8", newline="\n") as f:
        f.write("// GENERATED by bench/gen_schedule.py -- padding that shifts every global (layout test).\n")
        f.write("{\n" + body + "}\n")


def main_write(schedule_path=SCHEDULE_JSON, out_path=GEN_TXT, pad=0):
    """Validate the schedule, (re)write schedule.gen.txt and layout_pad.gen.txt; returns the schedule."""
    sched = load_schedule(schedule_path)
    with open(out_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(render(sched))
    write_layout_pad(pad)
    return sched


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--schedule", default=SCHEDULE_JSON)
    ap.add_argument("--out", default=GEN_TXT)
    ap.add_argument("--check", action="store_true", help="validate and print the table, write nothing")
    args = ap.parse_args()
    try:
        sched = load_schedule(args.schedule)
    except ScheduleError as e:
        print(f"schedule error: {e}", file=sys.stderr)
        sys.exit(1)
    if args.check:
        print(f"{'#':>2} {'id':<10} {'cmd_bytes':>9}")
        for i, s in enumerate(sched["steps"]):
            print(f"{i:>2} {s['id']:<10} {step_cmd_bytes(s):>9}")
        print(f"{len(sched['steps'])} steps, {total_frames(sched)} frames, all <= {CMD_BUF_BYTES} B/frame")
        return
    main_write(args.schedule, args.out)
    print(f"wrote {args.out}: {len(sched['steps'])} steps, {total_frames(sched)} frames")


if __name__ == "__main__":
    main()
