// Per-frame phase timing for measuring the firmware (the benchmark's phase breakdown).
//
// Off by default. Build a *_prof env (platformio.ini) to define EMU_PROFILE; without it every PROF_*
// macro below is empty and the firmware compiles exactly as before.
//
// Each phase accumulates microseconds over one frame; prof_frame_end() folds the frame into a window
// of PROF_WINDOW_MS, and prof_report() prints the window as one line:
//   PROF n=<frames> win=<ms> frame=<avg>/<max> vm=<avg>/<max> ... pushed=<count> bytes=<count> msgs=<count>
// avg/max are per frame in microseconds; counters are window totals. A frame is one host-loop
// iteration on the single/cpu builds, and one PRESENT on the ppu build.
#pragma once
#include <stdint.h>

enum ProfPhase : uint8_t {
    P_FRAME,     // wall time of the whole frame, idle included
    P_VM,        // guest instructions: emulate time minus syscalls               [single, cpu]
    P_SYS,       // every syscall, all kinds                                      [single, cpu]
    P_SUBMIT,    // PPU_SUBMIT syscall (single: decode + compose, cpu: the wire)  [single, cpu]
    P_DMA,       // PPU_DMA syscall: pak -> PPU RAM                               [single, cpu]
    P_UPLOAD,    // PPU_UPLOAD syscall: CPU memory -> PPU RAM                     [single, cpu]
    P_LOAD,      // ASSET_LOAD syscall: pak -> CPU memory                         [single, cpu]
    P_WAIT,      // cpu: blocked on READY before a send; ppu: waiting for a message
    P_XFER,      // SPI send: buffer prep + transmit                              [cpu]
    P_RECV,      // ppu_receive: decode + compose                                 [ppu]
    P_WRITE,     // MSG_PPU_WRITE: bytes into PPU RAM                             [ppu]
    P_COMPOSE,   // ppu_compose (inside SUBMIT on single, inside RECV on ppu)     [single, ppu]
    P_CONVERT,   // ppu_convert_rgb565                                            [single, ppu]
    P_CMP,       // changed-frame memcmp                                          [single]
    P_PUSH,      // tft.pushImage                                                 [single, ppu]
    P_IDLE,      // frame-pacing delay                                            [single, cpu]
    P_PRINT,     // writing the previous PROF line
    P_COUNT
};

enum ProfCounter : uint8_t {
    C_PUSHED,    // frames pushed to the TFT
    C_BYTES,     // bytes sent (cpu) / received (ppu) over the wire, padding included
    C_MSGS,      // wire messages sent / received
    C_COUNT
};

#ifdef EMU_PROFILE
#include <Arduino.h>

// Short enough that a step lasting ~1.5 s still yields several windows; one ~300-byte line per window
// is ~1.2 KB/s, well inside the 115200-baud link.
constexpr uint32_t PROF_WINDOW_MS = 250;

void     prof_add(ProfPhase p, uint32_t us);
void     prof_count(ProfCounter c, uint32_t v);
uint32_t prof_cur(ProfPhase p);        // this frame's running total
void     prof_syscall(uint16_t num, uint32_t us);
void     prof_frame_end();
void     prof_report();                // prints and resets once the window reaches PROF_WINDOW_MS

#define PROF_T0(t)          uint32_t t = micros()
#define PROF_ADD(p, t)      prof_add((p), micros() - (t))
#define PROF_COUNT(c, v)    prof_count((c), (v))
#define PROF_SYSCALL(n, t)  prof_syscall((n), micros() - (t))
#define PROF_VM(us_emu)     prof_add(P_VM, (us_emu) - prof_cur(P_SYS))
#define PROF_FRAME_END()    do { prof_frame_end(); prof_report(); } while (0)
#else
#define PROF_T0(t)
#define PROF_ADD(p, t)
#define PROF_COUNT(c, v)
#define PROF_SYSCALL(n, t)
#define PROF_VM(us_emu)
#define PROF_FRAME_END()
#endif
