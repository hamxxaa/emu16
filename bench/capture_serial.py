#!/usr/bin/env python3
"""Record the serial output of every connected board at once, for a two-chip benchmark run.

    mingw32-make bench-capture            (runs this with PlatformIO's Python, which has pyserial)

Waits until --boards USB serial ports are present, opens them all at 115200 without toggling
DTR/RTS (so the boards are not reset), and writes each port's lines to its own log file in
bench/results/v0.9/logs/. A status line every few seconds shows that both boards are talking.
Press Enter (or Ctrl+C) to stop. Each log is then named after the board that wrote it: a single-chip
board prints `== FPS ... convert+push` lines, a cpu board `== FPS` lines without them, and a ppu
board only PROF lines. For a single-chip run pass BOARDS=1. Needs pyserial (not stdlib).
"""
import argparse
import os
import sys
import threading
import time

try:
    import serial
    import serial.tools.list_ports
except ImportError:
    sys.exit("pyserial is missing: run this with PlatformIO's Python (mingw32-make bench-capture)")

HERE = os.path.dirname(os.path.abspath(__file__))
LOG_DIR = os.path.join(HERE, "results", "v0.9", "logs")


def usb_ports():
    return sorted(p.device for p in serial.tools.list_ports.comports() if p.hwid.upper().startswith("USB"))


class Capture(threading.Thread):
    def __init__(self, port, path, baud):
        super().__init__(daemon=True)
        self.port, self.path, self.baud = port, path, baud
        self.lines = self.prof = self.fps = 0
        self.last = ""
        self.error = None
        self.stop = threading.Event()

    def run(self):
        try:
            ser = serial.Serial()
            ser.port, ser.baudrate, ser.timeout = self.port, self.baud, 0.5
            ser.dtr = False                       # keep the auto-reset circuit idle: no reboot on open
            ser.rts = False
            ser.open()
        except serial.SerialException as e:
            self.error = str(e)
            return
        buf = b""
        with ser, open(self.path, "w", encoding="utf-8", newline="\n") as log:
            while not self.stop.is_set():
                try:
                    buf += ser.read(ser.in_waiting or 1)
                except serial.SerialException as e:
                    self.error = str(e)
                    break
                while b"\n" in buf:
                    raw, buf = buf.split(b"\n", 1)
                    line = raw.decode("utf-8", errors="replace").rstrip("\r")
                    log.write(line + "\n")
                    self.lines += 1
                    if line.startswith("PROF "):
                        self.prof += 1
                    if "== FPS" in line:
                        self.fps += 1
                        self.last = line
                    elif line.startswith("PROF ") and not self.last:
                        self.last = line[:60]
                log.flush()

    @property
    def role(self):
        if self.fps:
            return "single" if "convert+push" in self.last else "cpu"
        return "ppu" if self.prof else "?"


def enter_pressed():
    if os.name == "nt":
        import msvcrt
        while msvcrt.kbhit():
            if msvcrt.getwch() in "\r\n":
                return True
        return False
    import select
    return bool(select.select([sys.stdin], [], [], 0)[0]) and sys.stdin.readline() is not None


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--boards", type=int, default=2, help="number of boards to wait for (default 2)")
    ap.add_argument("--baud", type=int, default=115200)
    args = ap.parse_args()

    print(f"waiting for {args.boards} USB serial port(s)...")
    while len(usb_ports()) < args.boards:
        time.sleep(0.5)
    ports = usb_ports()
    os.makedirs(LOG_DIR, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    caps = [Capture(p, os.path.join(LOG_DIR, f"{stamp}_{p}.log"), args.baud) for p in ports]
    for c in caps:
        c.start()
    print(f"recording {', '.join(ports)}. Start bench on the device; press Enter here when DONE shows.")

    try:
        while True:
            for _ in range(10):
                time.sleep(0.5)
                if enter_pressed():
                    raise KeyboardInterrupt
            status = "  |  ".join(
                f"{c.port} [{c.role}] {c.lines} lines, {c.prof} PROF" + (f" ERROR {c.error}" if c.error else "")
                for c in caps)
            print(time.strftime("%H:%M:%S ") + status, flush=True)
    except KeyboardInterrupt:
        pass
    for c in caps:
        c.stop.set()
    for c in caps:
        c.join(timeout=3)

    print("stopped. Logs:")
    for c in caps:
        final = os.path.join(LOG_DIR, f"{stamp}_{c.role}.log") if c.role != "?" else c.path
        if final != c.path and not os.path.exists(final):
            os.replace(c.path, final)
        else:
            final = c.path
        print(f"  {c.port} ({c.role}): {final}")
        if c.role in ("single", "cpu", "ppu"):
            print(f"    python bench/parse_serial.py {os.path.relpath(final, os.path.dirname(HERE))} --config {c.role}")


if __name__ == "__main__":
    main()
