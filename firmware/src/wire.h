// wire.h — the inter-chip SPI link for the two-chip CPU/PPU split.
//
// The CPU chip is the SPI MASTER, the PPU chip is the SPI SLAVE; the READY line (PPU->CPU) is
// flow-control / frame-done. The chip's role comes from board.h. See docs/firmware.md.
#pragma once
#include <cstdint>
#include <cstddef>
#include "board.h"

// ── Message protocol ─────────────────────────────────────────────────────────
enum WireMsg : uint8_t {
    MSG_PING       = 0x00,   // link loopback: payload -> slave returns its FNV checksum
    MSG_PPU_CMD    = 0x01,   // a PPU command stream; may end in PRESENT
    MSG_PPU_WRITE  = 0x02,   // write bytes to PPU RAM at an addr (merges sys_ppu_dma + upload)
    MSG_RESET      = 0x03,   // clear PPU state
};

// ── Inter-chip pins ──────────────────────────────────────────────────────────
// N16R8 on both boards: octal PSRAM reserves GPIO 35-37, so the wire avoids them.
// Master pins (the CPU chip): the pins the TFT uses on a single-chip board.
#define WIRE_M_SCLK   12
#define WIRE_M_MOSI   11
#define WIRE_M_MISO   10
#define WIRE_M_CS      9
#define WIRE_M_READY   8   // input: the PPU chip raises it when armed, drops it while busy
// Slave pins (the PPU chip): its TFT keeps 8-12.
#define WIRE_S_SCLK    4
#define WIRE_S_MOSI    5
#define WIRE_S_MISO    6
#define WIRE_S_CS      7
#define WIRE_S_READY  15   // output: high = idle/armed, low = mid-transaction

// Biggest message the link buffers in one transaction (header + payload, padded to a multiple of 4).
// Covers the 2 KB PPU command buffer + small asset writes; large asset DMAs chunk to this size.
#define WIRE_MAX_MSG    4096
// How long the master waits on READY before declaring the link down. The auto environment prints a
// warning at this interval and keeps waiting.
#define WIRE_TIMEOUT_MS 1000

// FNV-1a 32-bit — the loopback checksum (same on both chips).
uint32_t wire_fnv1a(const uint8_t *data, size_t len);

// ── Transport API — the CPU<->PPU link ───────────────────────────────────────
// Message on the wire: [type:1][len_lo][len_hi][flags:1] then `len` payload bytes, padded to a
// multiple of 4 (ESP32 SPI-DMA needs word-aligned, 4-byte-multiple transfers). READY paces it: the
// master waits for the slave to raise READY before each send.
void wire_master_begin();
void wire_send(uint8_t type, const uint8_t *payload, uint16_t len);   // waits READY, sends one message
void wire_slave_begin();
int  wire_slave_receive(uint8_t *type_out, uint8_t *buf, int maxlen); // blocks for one message; -1 = ignore

// Loopback self-test entry points (the MSG_PING check; see selftest.h).
void wire_test_setup();
void wire_test_loop();
